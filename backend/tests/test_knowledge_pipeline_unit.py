import pytest

from app.knowledge.parsing import ParseFailure, chunks, normalize, parse, parse_isolated


def test_normalize_and_deterministic_chunks(tmp_path):
    text = "# 故障手册\n\n" + "数据库连接池耗尽，检查连接是否及时释放。\n\n" * 100
    path = tmp_path / "source"
    path.write_text(text, encoding="utf-8")
    parsed = parse(path, "text/markdown")
    pieces = chunks(parsed)
    assert pieces == chunks(parsed)
    assert [p.index for p in pieces] == list(range(len(pieces)))
    assert len(pieces) > 1
    assert pieces[-1].headings == ("故障手册",)
    for piece in pieces:
        assert piece.content == parsed.text[piece.char_start : piece.char_end]
    assert pieces[1].char_start < pieces[0].char_end
    assert normalize("a\r\nb\rc") == "a\nb\nc"


def test_parser_subprocess(tmp_path):
    path = tmp_path / "source"
    path.write_text("合成测试资料", encoding="utf-8")
    assert parse_isolated(path, "text/plain").text == "合成测试资料"


@pytest.mark.parametrize(
    "data,code", [(b"\xff", "TEXT_INVALID_UTF8"), (b" \n", "NO_EXTRACTABLE_TEXT")]
)
def test_bad_text(tmp_path, data, code):
    path = tmp_path / "source"
    path.write_bytes(data)
    with pytest.raises(ParseFailure, match=code):
        parse(path, "text/plain")


def test_scanned_pdf_fails(tmp_path):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    path = tmp_path / "blank.pdf"
    writer.write(path)
    with pytest.raises(ParseFailure, match="NO_EXTRACTABLE_TEXT"):
        parse(path, "application/pdf")


def test_page_provenance():
    from app.knowledge.parsing import ParsedDocument

    document = ParsedDocument("甲乙丙丁戊己庚辛", [(1, 0, 4), (2, 4, 8)], "", "digest")
    piece = chunks(document, size=8, overlap=1)[0]
    assert (piece.page_start, piece.page_end) == (1, 2)


def test_chinese_sentence_boundary_without_whitespace(tmp_path):
    path = tmp_path / "manual.txt"
    path.write_text("检查服务端口。重启前核对配置。", encoding="utf-8")
    document = parse(path, "text/plain")
    pieces = chunks(document, size=9, overlap=2)
    assert pieces[0].content == "检查服务端口。"
    assert pieces[1].char_start == pieces[0].char_end - 2
    assert pieces[-1].char_end == len(document.text)
