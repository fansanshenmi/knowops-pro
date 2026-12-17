"""Read-only source audit. Never deletes originals, including logically deleted documents."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.db.session import create_db_engine  # noqa: E402
from app.models.knowledge import KnowledgeVersion  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minimum-age-hours", type=int, default=24)
    args = parser.parse_args()
    if args.minimum_age_hours < 24:
        parser.error("Recovery grace period must be at least 24 hours")
    import time

    settings = Settings()
    engine = create_db_engine(settings)
    try:
        with Session(engine) as session:
            keys = set(session.scalars(select(KnowledgeVersion.storage_key)))
        files = list(settings.knowledge_storage_path.glob("*"))
        old = [
            p
            for p in files
            if p.is_file()
            and not p.is_symlink()
            and p.stat().st_mtime < time.time() - args.minimum_age_hours * 3600
        ]
        candidates = [p.name for p in old if p.name not in keys]
        missing = [key for key in keys if not (settings.knowledge_storage_path / key).is_file()]
        print(
            json.dumps(
                {"orphan_candidates": candidates, "missing_sources": missing, "read_only": True}
            )
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
