from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import docx
import httpx


class FileParseError(Exception):
    """Raised when a document cannot be parsed."""


class GoogleDocsAccessError(Exception):
    """Raised when a Google Docs URL is invalid or locked."""


@dataclass
class ParsedDocument:
    text: str
    font_anomalies: list[dict[str, Any]] = field(default_factory=list)
    dominant_font: str = ""
    dominant_size: float | None = None


def _norm_font(name: str | None) -> str:
    if not name:
        return ""
    return re.sub(r"^[A-Z]{6}\+", "", name.strip())


def parse_docx_bytes(data: bytes) -> ParsedDocument:
    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise FileParseError(f"Không thể đọc file .docx: {exc}") from exc

    paragraphs_text: list[str] = []
    table_lines: list[str] = []
    for table in doc.tables[:2]:
        for row in table.rows:
            cells = [" ".join(c.text.split()) for c in row.cells if c.text.strip()]
            if cells:
                table_lines.append(" | ".join(dict.fromkeys(cells)))

    body_run_styles: list[tuple[int, str, float | None, str]] = []
    style_counter: Counter[tuple[str, float | None]] = Counter()

    for idx, para in enumerate(doc.paragraphs):
        stripped = (para.text or "").strip()
        if not stripped:
            continue
        paragraphs_text.append(stripped)

        if len(stripped.split()) < 10:
            continue

        para_style_font = ""
        para_style_size: float | None = None
        if para.style and para.style.font:
            para_style_font = _norm_font(para.style.font.name)
            if para.style.font.size is not None:
                para_style_size = round(float(para.style.font.size.pt), 1)

        run_fonts: Counter[tuple[str, float | None]] = Counter()
        for run in para.runs:
            if not (run.text or "").strip():
                continue
            r_font = _norm_font(run.font.name) or para_style_font or "Default"
            r_size = (
                round(float(run.font.size.pt), 1)
                if run.font.size is not None
                else para_style_size
            )
            weight = len(run.text.strip())
            run_fonts[(r_font, r_size)] += weight
            style_counter[(r_font, r_size)] += weight

        if run_fonts:
            main_font, main_size = run_fonts.most_common(1)[0][0]
            body_run_styles.append((idx, main_font, main_size, stripped[:110]))

    dominant_font = ""
    dominant_size: float | None = None
    font_anomalies: list[dict[str, Any]] = []
    if style_counter:
        dominant_font, dominant_size = style_counter.most_common(1)[0][0]
        for idx, p_font, p_size, snippet in body_run_styles:
            font_diff = p_font != dominant_font and p_font != "Default" and dominant_font != "Default"
            size_diff = (
                p_size is not None
                and dominant_size is not None
                and abs(p_size - dominant_size) >= 1.5
            )
            if font_diff or size_diff:
                font_anomalies.append(
                    {
                        "paragraph_index": idx,
                        "font": p_font,
                        "size": p_size,
                        "dominant_font": dominant_font,
                        "dominant_size": dominant_size,
                        "snippet": snippet,
                    }
                )

    combined = []
    if table_lines:
        combined.extend(table_lines)
    combined.extend(paragraphs_text)
    full_text = "\n\n".join(combined).strip()

    if not full_text:
        raise FileParseError("File .docx không chứa nội dung văn bản.")

    return ParsedDocument(
        text=full_text,
        font_anomalies=font_anomalies,
        dominant_font=dominant_font,
        dominant_size=dominant_size,
    )


def parse_pdf_bytes(data: bytes) -> ParsedDocument:
    try:
        import fitz
    except ImportError as exc:
        raise FileParseError(f"Thiếu thư viện đọc PDF (PyMuPDF): {exc}") from exc

    try:
        pdf_doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise FileParseError(f"Không thể đọc file .pdf: {exc}") from exc

    pages_text: list[str] = []
    span_counter: Counter[tuple[str, float]] = Counter()
    block_styles: list[tuple[int, str, float, str]] = []

    try:
        for page_idx, page in enumerate(pdf_doc):
            pages_text.append(page.get_text("text").strip())
            try:
                page_dict = page.get_text("dict")
                for block in page_dict.get("blocks", []):
                    if block.get("type") != 0:
                        continue
                    block_text_parts: list[str] = []
                    block_counter: Counter[tuple[str, float]] = Counter()
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            stxt = (span.get("text") or "").strip()
                            if not stxt:
                                continue
                            block_text_parts.append(stxt)
                            fname = _norm_font(span.get("font")) or "Default"
                            fsize = round(float(span.get("size", 0.0)), 1)
                            block_counter[(fname, fsize)] += len(stxt)
                            span_counter[(fname, fsize)] += len(stxt)
                    joined = " ".join(block_text_parts)
                    if len(joined.split()) >= 12 and block_counter:
                        b_font, b_size = block_counter.most_common(1)[0][0]
                        block_styles.append((page_idx + 1, b_font, b_size, joined[:110]))
            except Exception:
                continue
    finally:
        pdf_doc.close()

    dominant_font = ""
    dominant_size: float | None = None
    font_anomalies: list[dict[str, Any]] = []
    if span_counter:
        dominant_font, dominant_size = span_counter.most_common(1)[0][0]
        for page_num, b_font, b_size, snippet in block_styles:
            font_diff = b_font.split("-")[0] != dominant_font.split("-")[0]
            size_diff = abs(b_size - dominant_size) >= 1.5
            if font_diff or size_diff:
                font_anomalies.append(
                    {
                        "paragraph_index": page_num,
                        "font": b_font,
                        "size": b_size,
                        "dominant_font": dominant_font,
                        "dominant_size": dominant_size,
                        "snippet": snippet,
                    }
                )

    full_text = "\n\n".join(p for p in pages_text if p).strip()
    if not full_text:
        raise FileParseError("File .pdf không chứa lớp văn bản trích xuất được (có thể là PDF scan dạng ảnh).")

    return ParsedDocument(
        text=full_text,
        font_anomalies=font_anomalies,
        dominant_font=dominant_font,
        dominant_size=dominant_size,
    )


def parse_document_bytes(data: bytes, filename: str) -> ParsedDocument:
    lower = (filename or "").lower()
    if lower.endswith(".docx"):
        return parse_docx_bytes(data)
    if lower.endswith(".pdf"):
        return parse_pdf_bytes(data)
    raise FileParseError(f"Định dạng file không được hỗ trợ: {filename} (chỉ hỗ trợ .docx và .pdf).")


def extract_google_doc_id(url: str) -> str | None:
    if not url:
        return None
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", url.strip())
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url.strip())
    if m2:
        return m2.group(1)
    return None


async def fetch_google_doc_docx(url: str) -> tuple[bytes, str]:
    doc_id = extract_google_doc_id(url)
    if not doc_id:
        raise GoogleDocsAccessError(f"Link Google Docs không hợp lệ: {url}")

    export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=docx"
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as client:
            resp = await client.get(export_url)
    except httpx.TimeoutException as exc:
        raise GoogleDocsAccessError(f"Quá thời gian tải Google Doc ({doc_id}).") from exc
    except Exception as exc:
        raise GoogleDocsAccessError(f"Lỗi kết nối khi tải Google Doc ({doc_id}): {exc}") from exc

    if resp.status_code in (401, 403):
        raise GoogleDocsAccessError(
            "File bị khóa quyền truy cập (401/403). Vui lòng bật 'Bất kỳ ai có đường liên kết đều có thể xem'."
        )
    if resp.status_code == 404:
        raise GoogleDocsAccessError("Không tìm thấy tài liệu Google Docs (404).")
    if resp.status_code != 200:
        raise GoogleDocsAccessError(f"Google Docs trả về mã lỗi HTTP {resp.status_code}.")

    content_type = (resp.headers.get("content-type") or "").lower()
    final_url = str(resp.url).lower()
    if "accounts.google.com" in final_url or ("text/html" in content_type and not resp.content.startswith(b"PK\x03\x04")):
        raise GoogleDocsAccessError("Tài liệu đang yêu cầu đăng nhập Google (chưa mở quyền xem công khai).")

    if not resp.content.startswith(b"PK\x03\x04"):
        raise GoogleDocsAccessError("Dữ liệu tải về từ Google Docs không phải định dạng .docx hợp lệ.")

    suggested_name = f"gdoc_{doc_id}.docx"
    cd = resp.headers.get("content-disposition") or ""
    fn_match = re.search(r"filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?", cd)
    if fn_match:
        raw_name = fn_match.group(1) or fn_match.group(2) or ""
        if raw_name:
            from urllib.parse import unquote
            suggested_name = unquote(raw_name).strip()
            if not suggested_name.lower().endswith(".docx"):
                suggested_name += ".docx"

    return resp.content, suggested_name
