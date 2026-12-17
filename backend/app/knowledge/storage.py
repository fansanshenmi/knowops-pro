"""Bounded local source storage. No client-controlled filesystem paths."""

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from pypdf import PdfReader


@dataclass(frozen=True)
class StoredFile:
    key: str
    filename: str
    sha256: str
    size: int
    mime: str


class FileStore:
    def __init__(self, root: Path, maximum: int = 5242880):
        self.root = root.resolve()
        self.maximum = maximum

    def path(self, key: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", key):
            raise ValueError("Invalid storage key")
        path = self.root / key
        if path.is_symlink():
            raise ValueError("Symlinks are forbidden")
        return path

    def save(self, upload: UploadFile) -> StoredFile:
        filename = upload.filename or ""
        suffix = Path(filename).suffix.lower()
        if (
            suffix not in {".txt", ".md", ".pdf"}
            or len(filename) > 255
            or any(ord(c) < 32 for c in filename)
        ):
            raise HTTPException(415, "Unsupported filename or type")
        self.root.mkdir(parents=True, exist_ok=True)
        key = uuid4().hex
        descriptor, temporary = tempfile.mkstemp(prefix=".upload-", dir=self.root)
        reservation = self.root / (".reserve-" + key)
        owned_reservation = published = False
        try:
            size, digest = 0, hashlib.sha256()
            with os.fdopen(descriptor, "wb") as output:
                while block := upload.file.read(65536):
                    size += len(block)
                    if size > self.maximum:
                        raise HTTPException(413, "File exceeds size limit")
                    digest.update(block)
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if size == 0:
                raise HTTPException(415, "Empty document")
            mime = validate_content(Path(temporary), suffix)
            # Random keys are never reused; replacement of an existing source is forbidden.
            # Exclusive reservation prevents cooperating writers from renaming over a source.
            reservation.touch(exist_ok=False)
            owned_reservation = True
            if self.path(key).exists():
                raise OSError("Storage key collision")
            os.rename(temporary, self.path(key))
            published = True
            if os.name == "posix":
                directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            return StoredFile(key, filename, digest.hexdigest(), size, mime)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            if published:
                self.path(key).unlink(missing_ok=True)
            raise
        finally:
            if owned_reservation:
                reservation.unlink(missing_ok=True)

    def discard(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)


def validate_content(path: Path, suffix: str) -> str:
    """At most 5 MiB text; PDF gate inspects structure, encryption and page count.

    Full extraction/resource limits belong to M2. Scanned PDFs are rejected there.
    Markdown is UTF-8 text: syntax cannot reliably distinguish it from plain text.
    """
    with path.open("rb") as stream:
        magic = stream.read(8)
    if suffix == ".pdf":
        if not magic.startswith(b"%PDF-"):
            raise HTTPException(415, "Invalid PDF signature")
        try:
            reader = PdfReader(path, strict=True)
            if reader.is_encrypted or not 1 <= len(reader.pages) <= 200:
                raise ValueError("Unsupported PDF")
        except Exception:
            raise HTTPException(415, "Invalid or unsupported PDF") from None
        return "application/pdf"
    if magic.startswith((b"%PDF-", b"PK", b"MZ", b"\x89PNG", b"\xff\xd8")):
        raise HTTPException(415, "Binary document is not text")
    try:
        with path.open(encoding="utf-8-sig", errors="strict") as stream:
            while block := stream.read(65536):
                if any(ord(c) < 32 and c not in "\n\r\t" for c in block):
                    raise ValueError("Binary controls")
    except (UnicodeError, ValueError):
        raise HTTPException(415, "Document must be UTF-8 text") from None
    return "text/markdown" if suffix == ".md" else "text/plain"
