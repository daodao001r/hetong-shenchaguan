from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Iterable

from pypdf import PdfReader


@dataclass
class ParsedDocument:
    file_name: str
    text: str
    order: int


def extract_document_text(file_name: str, file_bytes: bytes) -> str:
    suffix = Path(file_name).suffix.lower()
    if suffix == ".pdf":
        return extract_pdf_text(file_bytes)
    if suffix == ".docx":
        return extract_word_text(file_bytes)
    if suffix == ".doc":
        raise ValueError("暂不支持传统 .doc 格式，请先另存为 .docx 后再上传。")
    raise ValueError("仅支持 PDF、DOC、DOCX 文件。")


def extract_pdf_text(file_bytes: bytes) -> str:
    reader = PdfReader(BytesIO(file_bytes))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages).strip()


def extract_word_text(file_bytes: bytes) -> str:
    try:
        from docx import Document
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "当前环境缺少 python-docx 依赖，无法解析 Word 文档。请先执行：pip install python-docx"
        ) from exc
    document = Document(BytesIO(file_bytes))
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    return "\n".join(paragraphs).strip()


def parse_uploaded_documents(files: Iterable[object]) -> list[ParsedDocument]:
    parsed_documents: list[ParsedDocument] = []
    for index, uploaded_file in enumerate(files, start=1):
        file_name = getattr(uploaded_file, "name")
        file_bytes = uploaded_file.getvalue()
        text = extract_document_text(file_name, file_bytes)
        parsed_documents.append(
            ParsedDocument(
                file_name=file_name,
                text=text,
                order=index,
            )
        )
    return parsed_documents


def build_combined_document_text(parsed_documents: list[ParsedDocument]) -> str:
    combined_sections: list[str] = [
        "以下材料按上传顺序排列，后续文件可能对前文具备补充、修订、解释、附件或承上启下作用。",
        "审查时必须结合全部文件交叉理解，不得孤立解读单个文件。",
        "",
    ]
    for document in parsed_documents:
        combined_sections.extend(
            [
                f"【文件{document.order}：{document.file_name}】",
                document.text,
                "",
            ]
        )
    return "\n".join(combined_sections).strip()
