"""从 PDF / DOCX / PPTX / TXT / MD 中抽取纯文本。"""
import re
from pathlib import Path


class ExtractionError(Exception):
    pass


def _clean(text: str) -> str:
    text = text.replace("\x00", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ExtractionError("PDF 已加密，无法抽取文本")
        pages = [(page.extract_text() or "") for page in reader.pages]
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"PDF 解析失败：{exc}") from exc

    text = "\n\n".join(pages)
    if len(text.strip()) < 20:
        raise ExtractionError("PDF 没有可提取的文本，可能是扫描件")
    return text


def _extract_docx(path: Path) -> str:
    from docx import Document

    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ExtractionError(f"DOCX 解析失败：{exc}") from exc

    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_pptx(path: Path) -> str:
    from pptx import Presentation

    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ExtractionError(f"PPTX 解析失败：{exc}") from exc

    parts = []
    for index, slide in enumerate(prs.slides, start=1):
        parts.append(f"第 {index} 页")
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                for paragraph in shape.text_frame.paragraphs:
                    line = "".join(run.text for run in paragraph.runs).strip()
                    if line:
                        parts.append(line)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"备注：{notes}")
    return "\n".join(parts)


def _extract_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractionError("文本文件编码无法识别")


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        text = _extract_pdf(path)
    elif ext == ".docx":
        text = _extract_docx(path)
    elif ext == ".pptx":
        text = _extract_pptx(path)
    elif ext in {".txt", ".md"}:
        text = _extract_text_file(path)
    else:
        raise ExtractionError(f"不支持的文件类型：{ext}")

    text = _clean(text)
    if len(text) < 20:
        raise ExtractionError("文件内容太少，无法建立索引")
    return text
