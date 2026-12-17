"""Static knowledge schema; pgvector is mandatory and permission failures abort upgrade."""

from alembic import op

revision = "0004_create_knowledge"
down_revision = "0003_create_tickets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
CREATE TABLE knowledge_documents (
	title VARCHAR(200) NOT NULL,
	created_by UUID NOT NULL,
	active_version_id UUID,
	target_version_id UUID,
	version_counter INTEGER DEFAULT 0 NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_knowledge_documents PRIMARY KEY (id),
	CONSTRAINT ck_knowledge_documents_counter_nonnegative CHECK (version_counter >= 0),
        CONSTRAINT ck_knowledge_documents_title_length CHECK (char_length(btrim(title)) BETWEEN
1 AND 200),
        CONSTRAINT fk_knowledge_documents_created_by_users FOREIGN KEY(created_by) REFERENCES
users (id) ON DELETE RESTRICT
)
""")
    op.execute("""
CREATE TABLE knowledge_document_versions (
	document_id UUID NOT NULL,
	version_number INTEGER NOT NULL,
	original_filename VARCHAR(255) NOT NULL,
	storage_key VARCHAR(32) NOT NULL,
	content_sha256 CHAR(64) NOT NULL,
	mime_type VARCHAR(100) NOT NULL,
	file_size BIGINT NOT NULL,
	status VARCHAR(16) DEFAULT 'PENDING' NOT NULL,
	embedding_model VARCHAR(200) DEFAULT 'BAAI/bge-small-zh-v1.5' NOT NULL,
	embedding_dimension INTEGER DEFAULT 512 NOT NULL,
	pipeline_version VARCHAR(100) DEFAULT 'knowledge-v1' NOT NULL,
	chunk_count INTEGER DEFAULT 0 NOT NULL,
	error_code VARCHAR(100),
	completed_at TIMESTAMP WITH TIME ZONE,
	id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_knowledge_document_versions PRIMARY KEY (id),
	CONSTRAINT uq_knowledge_version_number UNIQUE (document_id, version_number),
	CONSTRAINT uq_knowledge_version_owner UNIQUE (document_id, id),
	CONSTRAINT uq_knowledge_storage_key UNIQUE (storage_key),
	CONSTRAINT ck_knowledge_document_versions_number_positive CHECK (version_number > 0),
        CONSTRAINT ck_knowledge_document_versions_file_size_bounds CHECK (file_size > 0 AND
file_size <= 5242880),
        CONSTRAINT ck_knowledge_document_versions_sha256_format CHECK (content_sha256 ~
'^[0-9a-f]{64}$'),
        CONSTRAINT ck_knowledge_document_versions_storage_key_format CHECK (storage_key ~
'^[0-9a-f]{32}$'),
        CONSTRAINT ck_knowledge_document_versions_mime_allowed CHECK (mime_type IN
('text/plain','text/markdown','application/pdf')),
        CONSTRAINT ck_knowledge_document_versions_status_allowed CHECK (status IN
('PENDING','PROCESSING','COMPLETED','FAILED')),
	CONSTRAINT ck_knowledge_document_versions_dimension_fixed CHECK (embedding_dimension = 512),
	CONSTRAINT ck_knowledge_document_versions_chunks_nonnegative CHECK (chunk_count >= 0),
        CONSTRAINT ck_knowledge_document_versions_completion_evidence CHECK (status <>
'COMPLETED' OR (chunk_count > 0 AND completed_at IS NOT NULL)),
        CONSTRAINT fk_knowledge_document_versions_document_id_knowledge_documents FOREIGN
KEY(document_id) REFERENCES knowledge_documents (id) ON DELETE RESTRICT
)
""")
    op.execute("""
CREATE TABLE knowledge_chunks (
	version_id UUID NOT NULL,
	chunk_index INTEGER NOT NULL,
	content TEXT NOT NULL,
	content_hash CHAR(64) NOT NULL,
	page_start INTEGER,
	page_end INTEGER,
	char_start INTEGER,
	char_end INTEGER,
	embedding VECTOR(512) NOT NULL,
	id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_knowledge_chunks PRIMARY KEY (id),
	CONSTRAINT uq_knowledge_chunk_index UNIQUE (version_id, chunk_index),
	CONSTRAINT ck_knowledge_chunks_index_nonnegative CHECK (chunk_index >= 0),
	CONSTRAINT ck_knowledge_chunks_content_nonempty CHECK (length(content) > 0),
	CONSTRAINT ck_knowledge_chunks_hash_format CHECK (content_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_knowledge_chunks_page_bounds CHECK ((page_start IS NULL AND page_end IS
NULL) OR (page_start IS NOT NULL AND page_end IS NOT NULL AND page_start > 0 AND page_end >=
page_start)),
        CONSTRAINT ck_knowledge_chunks_char_bounds CHECK ((char_start IS NULL AND char_end IS
NULL) OR (char_start IS NOT NULL AND char_end IS NOT NULL AND char_start >= 0 AND char_end >
char_start)),
        CONSTRAINT fk_knowledge_chunks_version_id_knowledge_document_versions FOREIGN
KEY(version_id) REFERENCES knowledge_document_versions (id) ON DELETE RESTRICT
)
""")
    op.execute("""
CREATE TABLE background_jobs (
	job_type VARCHAR(50) DEFAULT 'INDEX_KNOWLEDGE' NOT NULL,
	resource_id UUID NOT NULL,
	status VARCHAR(16) DEFAULT 'PENDING' NOT NULL,
	attempt_count INTEGER DEFAULT 0 NOT NULL,
	next_retry_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	lease_token UUID,
	lease_until TIMESTAMP WITH TIME ZONE,
	last_error_code VARCHAR(100),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_background_jobs PRIMARY KEY (id),
	CONSTRAINT uq_background_job_resource UNIQUE (job_type, resource_id),
	CONSTRAINT ck_background_jobs_type_allowed CHECK (job_type = 'INDEX_KNOWLEDGE'),
        CONSTRAINT ck_background_jobs_status_allowed CHECK (status IN
('PENDING','DISPATCHED','RUNNING','RETRY','SUCCEEDED','FAILED')),
	CONSTRAINT ck_background_jobs_attempt_nonnegative CHECK (attempt_count >= 0),
        CONSTRAINT ck_background_jobs_lease_pair CHECK ((lease_token IS NULL AND lease_until IS
NULL) OR (lease_token IS NOT NULL AND lease_until IS NOT NULL)),
        CONSTRAINT ck_background_jobs_running_lease CHECK (status <> 'RUNNING' OR lease_token IS
NOT NULL),
        CONSTRAINT fk_background_jobs_resource_id_knowledge_document_versions FOREIGN
KEY(resource_id) REFERENCES knowledge_document_versions (id) ON DELETE RESTRICT
)
""")
    op.execute("""
ALTER TABLE knowledge_documents ADD CONSTRAINT fk_knowledge_active_owner FOREIGN KEY(id,
active_version_id) REFERENCES knowledge_document_versions (document_id, id)
""")
    op.execute("""
ALTER TABLE knowledge_documents ADD CONSTRAINT fk_knowledge_target_owner FOREIGN KEY(id,
target_version_id) REFERENCES knowledge_document_versions (document_id, id)
""")


def downgrade() -> None:
    raise RuntimeError("Destructive knowledge downgrade requires an approved recovery plan")
