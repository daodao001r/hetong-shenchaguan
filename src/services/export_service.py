from __future__ import annotations

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile


def _get_document_class():
    try:
        from docx import Document
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "当前环境缺少 python-docx 依赖，无法导出 Word。请先执行：pip install python-docx"
        ) from exc
    return Document


def _sanitize_xml_text(text: str) -> str:
    sanitized_chars: list[str] = []
    for char in text or "":
        code = ord(char)
        is_valid = (
            code == 0x09
            or code == 0x0A
            or code == 0x0D
            or 0x20 <= code <= 0xD7FF
            or 0xE000 <= code <= 0xFFFD
            or 0x10000 <= code <= 0x10FFFF
        )
        if is_valid:
            sanitized_chars.append(char)
    return "".join(sanitized_chars)


def _chunk_text(text: str, chunk_size: int = 3000) -> list[str]:
    clean_text = _sanitize_xml_text(text)
    if not clean_text:
        return [""]
    return [clean_text[index:index + chunk_size] for index in range(0, len(clean_text), chunk_size)]


def _add_text_section(document, heading: str, text: str) -> None:
    document.add_heading(heading, level=2)
    blocks = [block.strip() for block in _sanitize_xml_text(text).splitlines()]
    non_empty_blocks = [block for block in blocks if block]
    if not non_empty_blocks:
        document.add_paragraph("暂无内容")
        return
    for block in non_empty_blocks:
        for chunk in _chunk_text(block):
            document.add_paragraph(chunk)


def build_text_docx(title: str, sections: list[tuple[str, str]]) -> bytes:
    Document = _get_document_class()
    document = Document()
    document.add_heading(_sanitize_xml_text(title), level=1)
    for heading, content in sections:
        _add_text_section(document, heading, content)
    buffer = BytesIO()
    document.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def sanitize_file_basename(file_name: str) -> str:
    cleaned = "".join(char if char not in '\\/:*?"<>|' else "_" for char in file_name)
    return cleaned.rsplit(".", 1)[0] if "." in cleaned else cleaned

def build_revision_docx(
    file_name: str,
    original_text: str,
    summary_output: str,
    revision_output: str,
) -> bytes:
    return build_text_docx(
        title="合同审查官 修订版导出",
        sections=[
            ("原始文件", file_name),
            ("终审汇总报告", summary_output),
            ("AI 修订版草稿", revision_output),
            ("原始文书备份", original_text),
        ],
    )


def build_analysis_docx(file_name: str, section_title: str, content: str) -> bytes:
    return build_text_docx(
        title=f"{section_title} 导出",
        sections=[
            ("原始文件", file_name),
            (section_title, content),
        ],
    )


def build_results_zip(file_entries: list[tuple[str, bytes]]) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as zip_file:
        for file_name, file_bytes in file_entries:
            zip_file.writestr(file_name, file_bytes)
    buffer.seek(0)
    return buffer.getvalue()
