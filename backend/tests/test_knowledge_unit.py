from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from pypdf import PdfWriter

from app.knowledge.storage import FileStore


def upload(data: bytes, name="example.txt"):
    return UploadFile(file=BytesIO(data), filename=name)


@pytest.mark.parametrize(
    "name,data",
    [("x.txt", b"hello"), ("x.md", b"# Heading\ntext"), ("../../x.txt", "中文文本".encode())],
)
def test_sources(tmp_path, name, data):
    store = FileStore(tmp_path)
    result = store.save(upload(data, name))
    import hashlib

    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert result.size == len(data)
    assert store.path(result.key).read_bytes() == data
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize(
    "name,data,code",
    [
        ("x.exe", b"text", 415),
        ("x.txt", b"", 415),
        ("x.txt", b"\x00abc", 415),
        ("x.txt", b"\xff", 415),
        ("x.pdf", b"hello", 415),
        ("x.txt", b"%PDF-1.7", 415),
        ("x.pdf", b"%PDF-invalid", 415),
    ],
)
def test_rejected(tmp_path, name, data, code):
    with pytest.raises(HTTPException) as error:
        FileStore(tmp_path).save(upload(data, name))
    assert error.value.status_code == code
    assert not list(tmp_path.iterdir())


def test_size_bound_and_cleanup(tmp_path):
    with pytest.raises(HTTPException) as error:
        FileStore(tmp_path, 10).save(upload(b"x" * 11))
    assert error.value.status_code == 413
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("key", ["../test", "/tmp/test", "a" * 31, "G" * 32])
def test_invalid_keys(tmp_path, key):
    with pytest.raises(ValueError):
        FileStore(tmp_path).path(key)


def test_pdf_structure_gate(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    stream = BytesIO()
    writer.write(stream)
    assert FileStore(tmp_path).save(upload(stream.getvalue(), "x.pdf")).mime == "application/pdf"
    writer.encrypt("test-only")
    encrypted = BytesIO()
    writer.write(encrypted)
    with pytest.raises(HTTPException):
        FileStore(tmp_path).save(upload(encrypted.getvalue(), "encrypted.pdf"))


def test_request_limit_before_multipart(client):
    response = client.post("/api/v1/knowledge/documents", content=b"x" * (5242880 + 65537))
    assert response.status_code == 413


def test_chunked_request_limit(client):
    boundary = "bounded-test"
    chunks = [
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="x.txt"\r\n\r\n'
        ).encode(),
        b"x" * (5242880 + 65537),
    ]
    response = client.post(
        "/api/v1/knowledge/documents",
        content=iter(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 413


def test_storage_collision_never_removes_original(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import app.knowledge.storage as storage

    key = "a" * 32
    (tmp_path / key).write_bytes(b"original")
    monkeypatch.setattr(storage, "uuid4", lambda: SimpleNamespace(hex=key))
    with pytest.raises(OSError):
        FileStore(tmp_path).save(upload(b"replacement"))
    assert (tmp_path / key).read_bytes() == b"original"
    assert len(list(tmp_path.iterdir())) == 1
