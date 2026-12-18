from __future__ import annotations

import io
import re
import unicodedata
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
    detected_format: str = ""


def _norm_font(name: str | None) -> str:
    if not name:
        return ""
    return re.sub(r"^[A-Z]{6}\+", "", name.strip())


def _font_family_key(name: str | None) -> str:
    """Normalize font name to base family so Bold/Italic/PSMT variants match the base font."""
    base = _norm_font(name)
    if not base:
        return ""
    base = base.split(",")[0].split("-")[0]
    base = re.sub(r"(?:PSMT|PS|MT|Regular|BoldItalic|Bold|Italic|Oblique|Light|Medium|Semibold|SemiBold|Black)$", "", base, flags=re.IGNORECASE)
    base = re.sub(r"[\s_]+", "", base).lower()
    return base or _norm_font(name).lower()


def parse_docx_bytes(data: bytes) -> ParsedDocument:
    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise FileParseError(f"Không thể đọc file .docx: {exc}") from exc

    paragraphs_text: list[str] = []
    table_lines: list[str] = []
    for table in doc.tables[:4]:
        if len(table.rows) > 14:
            continue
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
    full_text = unicodedata.normalize("NFC", "\n\n".join(combined)).strip()

    if not full_text:
        raise FileParseError("File .docx không chứa nội dung văn bản.")

    return ParsedDocument(
        text=full_text,
        font_anomalies=font_anomalies,
        dominant_font=dominant_font,
        dominant_size=dominant_size,
        detected_format="docx",
    )


_PUA_GLYPHS_RE = re.compile(r"[\ue000-\uf8ff]")


def _extract_pdf_page_text_and_styles(
    page: Any,
    page_idx: int,
    total_pages: int,
    span_counter: Counter[tuple[str, float]],
    block_styles: list[tuple[int, str, float, str, bool]],
) -> str:
    """Reconstruct page text from rawdict char bboxes so tight PDF word gaps (e.g. 3.25pt) become spaces."""
    try:
        page_dict = page.get_text("rawdict")
    except Exception:
        raw_fallback = _PUA_GLYPHS_RE.sub("", page.get_text("text") or "")
        return unicodedata.normalize("NFC", raw_fallback).strip()

    blocks_out: list[str] = []
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        lines_out: list[str] = []
        block_text_parts: list[str] = []
        block_counter: Counter[tuple[str, float]] = Counter()
        bold_chars = 0
        total_chars = 0

        for line in block.get("lines", []):
            parts: list[str] = []
            prev_x1: float | None = None
            prev_ch = ""
            prev_sz = 12.0

            for span in line.get("spans", []):
                sz = float(span.get("size") or 12.0)
                fname = _norm_font(span.get("font")) or "Default"
                fsize = round(sz, 1)
                flags = int(span.get("flags", 0))
                is_bold = bool(flags & 16) or ("bold" in fname.lower())

                span_chars: list[str] = []
                for c in span.get("chars", []):
                    raw_ch = c.get("c", "")
                    if not raw_ch:
                        continue
                    ch = _PUA_GLYPHS_RE.sub("", raw_ch)
                    if not ch:
                        continue
                    bbox = c.get("bbox")
                    if bbox and prev_x1 is not None and not ch.isspace() and not prev_ch.isspace():
                        gap = float(bbox[0]) - prev_x1
                        thresh = max(1.8, min(prev_sz, sz) * 0.18)
                        if gap >= thresh:
                            parts.append(" ")
                    parts.append(ch)
                    span_chars.append(ch)
                    if bbox:
                        prev_x1 = float(bbox[2])
                    prev_ch = ch
                    prev_sz = sz

                stxt = "".join(span_chars).strip()
                if stxt:
                    block_text_parts.append(stxt)
                    slen = len(stxt)
                    total_chars += slen
                    if is_bold:
                        bold_chars += slen
                    block_counter[(fname, fsize)] += slen
                    if page_idx > 0 or total_pages == 1:
                        span_counter[(fname, fsize)] += slen

            line_str = re.sub(r"[ \t]{2,}", " ", "".join(parts)).strip()
            if line_str:
                lines_out.append(line_str)

        if lines_out:
            blocks_out.append("\n".join(lines_out))

        joined = " ".join(lines_out) if lines_out else " ".join(block_text_parts)
        words_cnt = len(joined.split())
        is_toc_or_dots = bool(re.search(r"\.{5,}", joined))
        is_mostly_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.75
        if (
            (page_idx > 0 or total_pages == 1)
            and words_cnt >= 25
            and not is_toc_or_dots
            and not is_mostly_bold
            and block_counter
        ):
            b_font, b_size = block_counter.most_common(1)[0][0]
            block_styles.append((page_idx + 1, b_font, b_size, joined[:110], is_mostly_bold))

    page_text = "\n".join(blocks_out)
    return unicodedata.normalize("NFC", page_text).strip()


def parse_pdf_bytes(data: bytes) -> ParsedDocument:
    try:
        import pymupdf as fitz
    except ImportError:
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
    block_styles: list[tuple[int, str, float, str, bool]] = []

    try:
        total_pages = len(pdf_doc)
        for page_idx, page in enumerate(pdf_doc):
            pages_text.append(
                _extract_pdf_page_text_and_styles(page, page_idx, total_pages, span_counter, block_styles)
            )
    finally:
        pdf_doc.close()

    dominant_font = ""
    dominant_size: float | None = None
    font_anomalies: list[dict[str, Any]] = []
    if span_counter:
        # Compute dominant font family and dominant size independently so Bold/Italic variants merge cleanly
        family_weights: Counter[str] = Counter()
        size_weights: Counter[float] = Counter()
        best_font_for_family: dict[str, tuple[str, int]] = {}
        for (fname, fsize), w in span_counter.items():
            fkey = _font_family_key(fname)
            family_weights[fkey] += w
            size_weights[fsize] += w
            prev = best_font_for_family.get(fkey)
            if prev is None or w > prev[1]:
                best_font_for_family[fkey] = (fname, w)

        dom_family = family_weights.most_common(1)[0][0]
        dominant_font = best_font_for_family[dom_family][0]
        dominant_size = size_weights.most_common(1)[0][0]

        for page_num, b_font, b_size, snippet, _ in block_styles:
            b_family = _font_family_key(b_font)
            font_diff = (
                bool(b_family)
                and bool(dom_family)
                and b_family != dom_family
                and b_font != "Default"
                and dominant_font != "Default"
            )
            size_diff = dominant_size is not None and abs(b_size - dominant_size) >= 2.0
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
        detected_format="pdf",
    )


def parse_document_bytes(data: bytes, filename: str) -> ParsedDocument:
    lower = (filename or "").strip().lower()
    compact_ext = re.sub(r"\s+", "", lower)
    head = (data or b"").lstrip()[:8]

    if compact_ext.endswith(".docx") or (head.startswith(b"PK\x03\x04") and not compact_ext.endswith(".pdf")):
        return parse_docx_bytes(data)
    if compact_ext.endswith(".pdf") or head.startswith(b"%PDF-"):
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
