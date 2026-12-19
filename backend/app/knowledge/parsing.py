"""Deterministic normalized source positions; subprocess isolation for untrusted PDFs."""

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from pypdf import PdfReader

MAX_CHARS = 1_000_000
PARSER_VERSION = "text-pdf-v1"


class ParseFailure(Exception):
    pass


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    pages: list[tuple[int, int, int]]
    summary: str
    digest: str
    parser_version: str = PARSER_VERSION


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    headings: tuple[str, ...]


def normalize(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def parse(path: Path, mime: str) -> ParsedDocument:
    pages, parts, total = [], [], 0
    if path.stat().st_size > 5242880:
        raise ParseFailure("SOURCE_TOO_LARGE")
    if mime == "application/pdf":
        try:
            reader = PdfReader(path, strict=True)
            if reader.is_encrypted:
                raise ParseFailure("PDF_ENCRYPTED")
            if not 1 <= len(reader.pages) <= 200:
                raise ParseFailure("PDF_PAGE_LIMIT")
            for number, page in enumerate(reader.pages, 1):
                value = normalize(page.extract_text() or "")
                if total + len(value) > MAX_CHARS:
                    raise ParseFailure("TEXT_LIMIT")
                pages.append((number, total, total + len(value)))
                parts.append(value + "\n")
                total += len(value) + 1
        except ParseFailure:
            raise
        except Exception:
            raise ParseFailure("PDF_INVALID") from None
        value = "".join(parts)
    elif mime in {"text/plain", "text/markdown"}:
        try:
            value = normalize(path.read_text(encoding="utf-8-sig", errors="strict"))
        except UnicodeError:
            raise ParseFailure("TEXT_INVALID_UTF8") from None
    else:
        raise ParseFailure("SOURCE_TYPE")
    if len(value) > MAX_CHARS:
        raise ParseFailure("TEXT_LIMIT")
    if not value.strip():
        raise ParseFailure("NO_EXTRACTABLE_TEXT")
    return ParsedDocument(
        value, pages, value.strip()[:200], hashlib.sha256(value.encode()).hexdigest()
    )


def parse_isolated(path: Path, mime: str) -> ParsedDocument:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.knowledge.parsing", str(path), mime],
            capture_output=True,
            timeout=30,
            check=False,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        )
    except subprocess.TimeoutExpired:
        raise ParseFailure("PARSE_TIMEOUT") from None
    if result.returncode:
        code = result.stdout.decode(errors="ignore").strip()
        if code not in {
            "PDF_ENCRYPTED",
            "PDF_PAGE_LIMIT",
            "TEXT_LIMIT",
            "PDF_INVALID",
            "TEXT_INVALID_UTF8",
            "SOURCE_TYPE",
            "NO_EXTRACTABLE_TEXT",
            "SOURCE_TOO_LARGE",
        }:
            code = "PARSE_RESOURCE_FAILURE"
        raise ParseFailure(code)
    try:
        return ParsedDocument(**json.loads(result.stdout))
    except (ValueError, TypeError):
        raise ParseFailure("PARSE_INVALID_RESULT") from None


def chunks(document: ParsedDocument, size: int = 350, overlap: int = 50) -> list[Chunk]:
    if not 0 <= overlap < size:
        raise ValueError("Overlap must be smaller than chunk size")
    text = document.text
    # A standalone thematic break separates independent runbook sections.
    # Keep the normal sliding window for long sections and original citation offsets.
    if not document.pages and text.startswith("#") and "\n\n---\n\n" in text:
        sections = text.split("\n\n---\n\n")
        if len(sections) > 5000:
            raise ParseFailure("CHUNK_LIMIT")
        result = []
        offset = 0
        for section in sections:
            if section.strip():
                part = ParsedDocument(section, [], "", "")
                for piece in chunks(part, size, overlap):
                    result.append(
                        Chunk(
                            len(result),
                            piece.content,
                            offset + piece.char_start,
                            offset + piece.char_end,
                            None,
                            None,
                            piece.headings,
                        )
                    )
                    if len(result) > 5000:
                        raise ParseFailure("CHUNK_LIMIT")
            offset += len(section) + len("\n\n---\n\n")
        return result
    tokens = list(re.finditer(r"[\u4e00-\u9fff]|[A-Za-z0-9_]{1,16}|[^\s]", text))
    headings = list(re.finditer(r"(?m)^(#{1,6})[ \t]+(.+)$", text))
    result, cursor = [], 0
    while cursor < len(tokens):
        end_token = min(cursor + size, len(tokens))
        start = tokens[cursor].start()
        end = tokens[end_token - 1].end()
        # Prefer a paragraph/sentence ending near the desired maximum size.
        if end_token < len(tokens):
            lower = tokens[cursor + max(overlap, size * 2 // 3)].start()
            boundaries = list(re.finditer(r"\n\n|[。！？]|[.!?](?=\s|$)", text[lower:end]))
            if boundaries:
                end = lower + boundaries[-1].end()
                while end_token > cursor + overlap + 1 and tokens[end_token - 1].start() >= end:
                    end_token -= 1
        stack: list[str] = []
        for heading in headings:
            if heading.start() > start:
                break
            level = len(heading.group(1))
            stack = stack[: level - 1] + [heading.group(2)]
        intersect = [page for page, first, last in document.pages if last > start and first < end]
        result.append(
            Chunk(
                len(result),
                text[start:end],
                start,
                end,
                intersect[0] if intersect else None,
                intersect[-1] if intersect else None,
                tuple(stack),
            )
        )
        if end_token == len(tokens):
            break
        cursor = max(cursor + 1, end_token - overlap)
    if not result:
        raise ParseFailure("NO_CHUNKS")
    if len(result) > 5000:
        raise ParseFailure("CHUNK_LIMIT")
    return result


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    try:
        print(json.dumps(asdict(parse(Path(sys.argv[1]), sys.argv[2])), ensure_ascii=True))
    except ParseFailure as error:
        print(str(error))
        raise SystemExit(2) from None
