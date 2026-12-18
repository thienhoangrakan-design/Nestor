from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

import httpx

from app.config import LLAMA_BASE_URL, LLAMA_SERVER_BIN, OLLAMA_BASE_URL
from app.schemas import FlaggedPassage, NestorFeedbackOutput, NestorGradingOutput, SectionDigest
from app.services.setup_downloader import get_active_local_model, get_installed_ggufs
from app.services.web_factcheck import check_internet_reachable, factcheck_literature_web

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
STRONG_GEMINI_MODEL = "gemini-3.5-flash"

GEMINI_MODEL_PRESETS: list[dict[str, str]] = [
    {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (Nhanh — Free & Paid)", "tier": "fast"},
    {"id": "gemini-4-neon", "label": "Gemini 4 Neon (Cân bằng sâu sắc — Pro/Paid)", "tier": "balanced"},
    {"id": "gemini-4-carbon", "label": "Gemini 4 Carbon (Suy luận mạnh nhất — Pro/Paid)", "tier": "strong"},
    {"id": "gemini-4-argon", "label": "Gemini 4 Argon (Suy luận tối ưu token — Pro/Paid)", "tier": "strong"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Siêu nhẹ — Free & Paid)", "tier": "fast"},
    {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (Cân bằng tốc độ/chất lượng)", "tier": "balanced"},
    {"id": "gemini-3.5-flash", "label": "Gemini 3.5 Flash (Flash tiêu chuẩn)", "tier": "balanced"},
    {"id": "gemini-3.1-pro-preview", "label": "Gemini 3.1 Pro Preview (Pro chuyên sâu)", "tier": "strong"},
]

GEMINI_FALLBACK_CANDIDATES = (
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.5-flash",
    "gemini-4-neon",
    "gemini-4-carbon",
)

GEMINI_QUOTA_FALLBACK_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
)

LOCAL_GRADING_JSON_TEMPLATE = """{
  "diem_de_xuat": 7.5,
  "rubric_breakdown": [{"criterion": "Tên tiêu chí", "max_score": 4.0, "score": 3.0, "comment": "Nhận xét"}],
  "common_errors": ["Lỗi cần sửa 1"],
  "diem_manh": ["Điểm mạnh 1", "Điểm mạnh 2"],
  "diem_can_cai_thien": ["Hạn chế 1"],
  "goi_y_sua_bai": ["Gợi ý 1"],
  "nhan_xet_chi_tiet": "Nhận xét chuyên môn cho giảng viên",
  "nhan_xet_gui_sinh_vien": "Nhận xét sư phạm gửi thẳng sinh viên (3-5 câu, KHÔNG nhắc AI)",
  "citation_checks": [{"quote_or_claim": "Trích dẫn", "status": "Chính xác", "explanation": "Giải thích"}],
  "ai_risk_level": "Thấp",
  "ai_summary": "Tóm tắt đánh giá văn phong",
  "ai_flagged_passages": [{"exact_quote": "Nguyên văn đoạn nghi ngờ", "risk_level": "Trung bình", "category": "Cú pháp rập khuôn / Văn dịch", "reason": "Lý do"}],
  "oral_questions": []
}"""

LOCAL_FEEDBACK_JSON_TEMPLATE = """{
  "diem_manh": ["Điểm mạnh 1", "Điểm mạnh 2"],
  "diem_can_cai_thien": ["Hạn chế 1", "Hạn chế 2"],
  "goi_y_sua_bai": ["Gợi ý 1", "Gợi ý 2"],
  "nhan_xet_gui_sinh_vien": "Đoạn nhận xét sư phạm hoàn chỉnh 4-6 câu gửi trực tiếp cho sinh viên"
}"""

LOCAL_SECTION_DIGEST_TEMPLATE = """{
  "section_summary": "Tóm tắt luận điểm, chiều sâu và chất lượng phần này",
  "strengths": ["Điểm mạnh 1"],
  "weaknesses": ["Hạn chế 1"],
  "citations_mentioned": ["Tác phẩm / Tác giả / Nhà phê bình được dẫn"],
  "style_notes": "Nhận xét ngắn về giọng văn và dấu hiệu AI",
  "suspected_ai_quotes": [{"exact_quote": "Nguyên văn 1-2 câu đáng ngờ", "risk_level": "Trung bình", "category": "Cú pháp rập khuôn / Văn dịch", "reason": "Lý do ngắn"}]
}"""

_HEADING_LINE_RE = re.compile(
    r"^(?:CHƯƠNG|Chương|PHẦN|Phần|MỤC|Mục|LỜI MỞ ĐẦU|MỞ ĐẦU|ĐẶT VẤN ĐỀ|KẾT LUẬN|TÀI LIỆU THAM KHẢO|[IVX]+\.\s+\S|\d+(?:\.\d+)*\.?\s+\S)"
)
_MAJOR_HEADING_RE = re.compile(
    r"^(?:CHƯƠNG|Chương|PHẦN|Phần|LỜI MỞ ĐẦU|MỞ ĐẦU|ĐẶT VẤN ĐỀ|KẾT LUẬN|TÀI LIỆU THAM KHẢO|[IVX]+\.\s+\S)"
)
_VALID_CATEGORIES = {
    "Tư duy tự giải thích",
    "Thiếu chủ quan / Giọng điệu vô hồn",
    "Cú pháp rập khuôn / Văn dịch",
    "Sáo rỗng / Bịa chi tiết neo",
}


def _split_long_block(block: str, chunk_limit: int) -> list[str]:
    """Split an oversized block cleanly on lines or sentence boundaries without mid-word cuts."""
    if len(block) <= chunk_limit:
        return [block]
    pieces: list[str] = []
    lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
    if len(lines) > 1:
        cur = ""
        for ln in lines:
            if len(ln) > chunk_limit:
                if cur:
                    pieces.append(cur)
                    cur = ""
                pieces.extend(_split_long_block(ln, chunk_limit))
                continue
            cand = f"{cur}\n{ln}" if cur else ln
            if len(cand) > chunk_limit and cur:
                pieces.append(cur)
                cur = ln
            else:
                cur = cand
        if cur:
            pieces.append(cur)
        return pieces

    # Single huge line: split at sentence endings (. ! ?)
    sentences = re.split(r"(?<=[.!?…])\s+", block)
    cur = ""
    for sent in sentences:
        if len(sent) > chunk_limit:
            if cur:
                pieces.append(cur)
                cur = ""
            for start in range(0, len(sent), chunk_limit):
                pieces.append(sent[start : start + chunk_limit].strip())
            continue
        cand = f"{cur} {sent}" if cur else sent
        if len(cand) > chunk_limit and cur:
            pieces.append(cur)
            cur = sent
        else:
            cur = cand
    if cur:
        pieces.append(cur)
    return pieces


def split_essay_into_sections(
    text: str,
    max_chunk_chars: int = 12000,
    max_sections: int = 12,
) -> list[dict[str, Any]]:
    """Split a long BA/MA literature essay into coherent academic sections without dropping content."""
    clean = (text or "").replace("\r\n", "\n").strip()
    if not clean:
        return []

    max_sections = max(1, int(max_sections))
    chunk_limit = max(1200, int(max_chunk_chars))
    if len(clean) > chunk_limit * max_sections:
        chunk_limit = max(chunk_limit, (len(clean) // max_sections) + 500)

    raw_paras = [p.strip() for p in re.split(r"\n{2,}", clean) if p.strip()]
    units: list[str] = []
    for p in raw_paras:
        if len(p) <= chunk_limit:
            units.append(p)
        else:
            units.extend(_split_long_block(p, chunk_limit))

    buckets: list[tuple[str, list[str], int]] = []
    cur_title = "Phần mở đầu / Nội dung đầu bài"
    cur_paras: list[str] = []
    cur_len = 0

    for para in units:
        first_line = para.split("\n", 1)[0].strip()
        is_heading = len(first_line) <= 140 and bool(_HEADING_LINE_RE.match(first_line))
        is_major = len(first_line) <= 140 and bool(_MAJOR_HEADING_RE.match(first_line))

        if is_heading and not cur_paras:
            cur_title = first_line

        would_exceed = cur_paras and (cur_len + len(para) + 2 > chunk_limit)
        major_break = is_major and cur_paras and cur_len >= int(chunk_limit * 0.45)

        if would_exceed or major_break:
            buckets.append((cur_title, cur_paras, cur_len))
            cur_title = first_line if is_heading else f"Phần tiếp theo ({len(buckets) + 1})"
            cur_paras = [para]
            cur_len = len(para)
        else:
            cur_paras.append(para)
            cur_len += len(para) + (2 if len(cur_paras) > 1 else 0)

    if cur_paras:
        buckets.append((cur_title, cur_paras, cur_len))

    # Merge tiny trailing tails if we exceeded max_sections
    while len(buckets) > max_sections and len(buckets) >= 2:
        t1, p1, l1 = buckets[-2]
        t2, p2, l2 = buckets[-1]
        buckets[-2] = (t1, p1 + p2, l1 + l2 + 2)
        buckets.pop()

    total = len(buckets)
    sections: list[dict[str, Any]] = []
    for idx, (title, paras, _) in enumerate(buckets, start=1):
        sec_text = "\n\n".join(paras)
        sections.append(
            {
                "index": idx,
                "total": total,
                "title": title,
                "text": sec_text,
                "word_count": len(sec_text.split()),
            }
        )
    return sections


def _sample_essay_across_sections(text: str, max_chars: int) -> str:
    """Create a multi-chapter sampled excerpt covering start, middle, and conclusion evenly."""
    raw = (text or "").strip()
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw
    sections = split_essay_into_sections(raw, max_chunk_chars=max(4000, len(raw) // 6), max_sections=6)
    if len(sections) <= 1:
        return _smart_trim_essay_for_budget(raw, max_chars)
    per_sec = max(350, (max_chars - 120 * len(sections)) // len(sections))
    chunks: list[str] = []
    for sec in sections:
        excerpt = sec["text"][:per_sec].rstrip()
        chunks.append(f"--- [{sec['index']}/{sec['total']}] {sec['title']} ---\n{excerpt}")
    return "\n\n".join(chunks)[:max_chars]


def _smart_trim_essay_for_budget(text: str, max_chars: int) -> str:
    raw = text or ""
    if max_chars <= 0 or len(raw) <= max_chars:
        return raw
    if max_chars < 600:
        return raw[:max_chars]
    head_len = int(max_chars * 0.45)
    mid_len = int(max_chars * 0.25)
    tail_len = max_chars - head_len - mid_len
    mid_start = max(head_len, (len(raw) - mid_len) // 2)
    return (
        raw[:head_len].rstrip()
        + "\n\n[... ĐÃ LƯỢC BỚT MỘT PHẦN ĐOẠN GIỮA ĐỂ VỪA BỘ NHỚ ...]\n\n"
        + raw[mid_start : mid_start + mid_len].strip()
        + "\n\n[... ĐOẠN KẾT BÀI ...]\n\n"
        + raw[-tail_len:].lstrip()
    )


_GEMINI_GROUNDING_UNAVAILABLE_UNTIL: float = 0.0
_GEMINI_FALLBACK_COOLDOWN_UNTIL: dict[str, float] = {}


def _is_gemini_grounding_available_now(enable_web_grounding: bool) -> bool:
    return bool(enable_web_grounding) and (time.monotonic() >= _GEMINI_GROUNDING_UNAVAILABLE_UNTIL)


def _mark_gemini_grounding_unavailable(cooldown_seconds: float = 600.0) -> None:
    global _GEMINI_GROUNDING_UNAVAILABLE_UNTIL
    _GEMINI_GROUNDING_UNAVAILABLE_UNTIL = time.monotonic() + cooldown_seconds


def _is_gemini_fallback_cooled_down(model_name: str) -> bool:
    return time.monotonic() < _GEMINI_FALLBACK_COOLDOWN_UNTIL.get(model_name, 0.0)


def _mark_gemini_fallback_failed(model_name: str, cooldown_seconds: float = 120.0) -> None:
    _GEMINI_FALLBACK_COOLDOWN_UNTIL[model_name] = time.monotonic() + cooldown_seconds


def _is_gemini_grounding_error(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "429",
            "resource_exhausted",
            "quota",
            "403",
            "permission_denied",
            "failed_precondition",
            "google_search",
            "search grounding",
            "grounding",
            "tools",
        )
    )


async def _get_llama_context_size() -> int:
    try:
        async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
            r = await client.get(f"{LLAMA_BASE_URL}/props")
            if r.status_code == 200:
                n_ctx = int(
                    (r.json().get("default_generation_settings") or {}).get("n_ctx") or 0
                )
                if n_ctx >= 2048:
                    return n_ctx
    except Exception:
        pass
    return 8192


class BrainExecutionError(Exception):
    """Raised when the selected AI brain fails to produce a valid grading response."""


def _is_gemini_quota_error(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return any(tok in low for tok in ("429", "resource_exhausted", "quota", "rate-limit", "rate limit"))


def _is_gemini_overload_error(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "503",
            "500",
            "502",
            "504",
            "unavailable",
            "high demand",
            "overloaded",
            "deadline_exceeded",
            "resource temporarily unavailable",
            "timed out",
        )
    )


def _is_gemini_cascadable_error(err_msg: str) -> bool:
    return _is_gemini_quota_error(err_msg) or _is_gemini_overload_error(err_msg)


def _is_gemini_hard_zero_quota(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return any(
        tok in low
        for tok in ("limit: 0", "exceeded your current quota", "check your plan and billing")
    )


def _gemini_quota_fallback_models(failed_model: str) -> list[str]:
    return [m for m in GEMINI_QUOTA_FALLBACK_MODELS if m != failed_model]


def _gemini_reason_label(reason_kind: str) -> str:
    if reason_kind == "overload":
        return "Gemini quá tải máy chủ 503"
    if reason_kind == "mixed":
        return "Gemini quá tải 503 / hết hạn mức 429"
    return "Gemini hết hạn mức 429"


def _format_gemini_quota_error(initial_model: str, tried_models: list[str], reason_kind: str = "quota") -> str:
    tried = ", ".join(tried_models) if tried_models else initial_model
    if reason_kind == "overload":
        headline = f"Máy chủ Google Gemini đang quá tải (503 UNAVAILABLE) trên các model: {tried}."
        action_1 = (
            "(1) Bấm 'Chọn Não' -> đổi model mặc định sang gemini-3.5-flash-lite hoặc gemini-4-hydrogen, "
            "hoặc giữ chế độ 'Tự động (Ưu tiên Internet -> Cục bộ)' để Nestor tự chuyển sang Não cục bộ Qwen2.5-7B;"
        )
    elif reason_kind == "mixed":
        headline = f"Gemini đang quá tải máy chủ (503) hoặc hết hạn mức (429) trên các model: {tried}."
        action_1 = (
            "(1) Bấm 'Chọn Não' -> chọn gemini-3.5-flash-lite / gemini-4-hydrogen, "
            "hoặc bật chế độ 'Tự động (Ưu tiên Internet -> Cục bộ)' để Nestor tự chạy trên Não cục bộ Qwen2.5-7B;"
        )
    else:
        headline = f"Gemini đã hết hạn mức API (429 RESOURCE_EXHAUSTED) trên model: {tried}."
        action_1 = (
            "(1) Bấm 'Chọn Não' -> chọn model nhẹ hơn (gemini-3.5-flash-lite hoặc gemini-4-hydrogen), "
            "hoặc chuyển sang chế độ 'Tự động (Ưu tiên Internet -> Cục bộ)' để Nestor tự chuyển sang Não cục bộ Qwen2.5-7B;"
        )
    return (
        f"{headline} Cách khắc phục: {action_1} "
        "(2) Hoặc thử lại sau 1–2 phút / kiểm tra gói tại aistudio.google.com."
    )


class GeminiQuotaExhaustedError(BrainExecutionError):
    """Raised when Gemini is unavailable across the configured model and lighter Gemini fallbacks (429 or 503 overload)."""

    def __init__(self, initial_model: str, tried_models: list[str], detail: str = "", reason_kind: str = "quota") -> None:
        self.initial_model = initial_model
        self.tried_models = tried_models
        self.detail = detail
        self.reason_kind = reason_kind
        super().__init__(_format_gemini_quota_error(initial_model, tried_models, reason_kind=reason_kind))


class CloudApiQuotaOrOverloadError(BrainExecutionError):
    """Raised when an OpenAI-compatible Cloud API (OpenRouter/Groq/Mistral/OpenAI) returns 429 or 502/503/504."""


def round_score(value: float, step: float, max_scale: float) -> float:
    clamped = max(0.0, min(float(max_scale), float(value)))
    if step <= 0:
        return round(clamped, 2)
    rounded = round(clamped / step) * step
    return round(max(0.0, min(float(max_scale), rounded)), 4)


async def check_llama_server_health() -> bool:
    try:
        async with httpx.AsyncClient(timeout=0.8, trust_env=False) as client:
            r = await client.get(f"{LLAMA_BASE_URL}/health")
            if r.status_code == 200:
                return True
            r2 = await client.get(f"{LLAMA_BASE_URL}/v1/models")
            return r2.status_code == 200
    except Exception:
        return False


async def check_ollama_health() -> bool:
    try:
        async with httpx.AsyncClient(timeout=0.8, trust_env=False) as client:
            r = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            return r.status_code == 200
    except Exception:
        return False


async def check_local_llm_health() -> tuple[bool, str]:
    llama_ok, ollama_ok = await asyncio.gather(
        check_llama_server_health(),
        check_ollama_health(),
    )
    if llama_ok:
        return True, "llama.cpp"
    if ollama_ok:
        return True, "ollama"
    return False, "offline"


async def get_brain_status(settings: dict[str, str], check_net: bool = True) -> dict[str, Any]:
    if check_net:
        (local_online, local_engine), internet_ok = await asyncio.gather(
            check_local_llm_health(),
            check_internet_reachable(),
        )
    else:
        local_online, local_engine = await check_local_llm_health()
        internet_ok = True
    installed = get_installed_ggufs()
    active_local = (settings.get("local_model_name") or "").strip() or get_active_local_model()
    gemini_ready = bool((settings.get("gemini_api_key") or "").strip())
    openai_ready = bool((settings.get("openai_api_key") or "").strip())
    mode = settings.get("brain_mode", "auto_online_first")

    if mode == "gemini" or (mode == "auto_online_first" and gemini_ready and internet_ok):
        active_brain = "gemini"
        active_label = f"Gemini ({settings.get('gemini_default_model', DEFAULT_GEMINI_MODEL)})"
    elif mode == "openai_compat" or (mode == "auto_online_first" and openai_ready and internet_ok):
        active_brain = "openai_compat"
        active_label = f"Cloud API ({settings.get('openai_model', 'gpt-4o-mini')})"
    else:
        active_brain = "local_gguf"
        model_tag = active_local or "Chưa có GGUF"
        active_label = f"Não cục bộ ({model_tag})"

    return {
        "brain_mode": mode,
        "active_brain": active_brain,
        "active_brain_label": active_label,
        "internet_reachable": internet_ok,
        "enable_web_grounding": settings.get("enable_web_grounding", "true") == "true",
        "gemini_configured": gemini_ready,
        "openai_configured": openai_ready,
        "local_llm_online": local_online,
        "local_engine": local_engine,
        "installed_gguf_models": installed,
        "active_local_model": active_local,
        "llama_binary_present": LLAMA_SERVER_BIN.exists(),
    }


async def resolve_brain_for_task(
    settings: dict[str, str],
    assignment: dict[str, Any],
    anomaly_flag: bool,
    layer1_risk_score: int,
    force_strong: bool = False,
) -> tuple[str, str]:
    """Return (brain_kind, model_name) obeying Online-First priority or explicit user override."""
    mode = settings.get("brain_mode", "auto_online_first")
    use_strong = (
        force_strong
        or (assignment.get("cap_hoc") == "cao_hoc" and settings.get("use_strong_for_cao_hoc", "true") == "true")
        or ((anomaly_flag or layer1_risk_score >= 55) and settings.get("use_strong_for_high_risk", "true") == "true")
    )

    gemini_key = (settings.get("gemini_api_key") or "").strip()
    openai_key = (settings.get("openai_api_key") or "").strip()
    local_model = (settings.get("local_model_name") or "").strip() or get_active_local_model() or "local-gguf"

    def _gemini_model() -> str:
        if use_strong:
            return (settings.get("gemini_strong_model") or STRONG_GEMINI_MODEL).strip()
        return (settings.get("gemini_default_model") or DEFAULT_GEMINI_MODEL).strip()

    def _openai_model() -> str:
        if use_strong:
            return (settings.get("openai_strong_model") or settings.get("openai_model") or "gpt-4o").strip()
        return (settings.get("openai_model") or "gpt-4o-mini").strip()

    if mode == "gemini":
        return "gemini", _gemini_model()
    if mode == "openai_compat":
        return "openai_compat", _openai_model()
    if mode == "local_gguf":
        return "local_gguf", local_model

    # auto_online_first: Gemini -> OpenAI-compat -> Local GGUF
    if gemini_key:
        if await check_internet_reachable():
            return "gemini", _gemini_model()
    if openai_key:
        if await check_internet_reachable():
            return "openai_compat", _openai_model()
    return "local_gguf", local_model


def build_nestor_grading_prompt(
    assignment: dict[str, Any],
    submission_text: str,
    layer1: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    sample_essays: list[dict[str, Any]],
    anomaly_info: dict[str, Any],
    web_context: str = "",
    strict_mode: bool = False,
    max_essay_chars: int = 32000,
    max_sample_chars: int = 1600,
) -> str:
    cap_hoc_label = "Cao học (Thạc sĩ Văn học)" if assignment.get("cap_hoc") == "cao_hoc" else "Cử nhân Văn học"
    scale = float(assignment.get("thang_diem") or 10.0)
    rounding = float(assignment.get("buoc_lam_tron") or 0.25)

    rules_block = "\n".join(
        f"- [{r.get('nhom', 'chung')}] {r['noi_dung']}" for r in memory_rules
    ) or "- Chấm công tâm theo rubric học thuật ngành Văn học."

    if sample_essays:
        max_samples = 2 if max_sample_chars <= 700 else 4
        parts = []
        for idx, smp in enumerate(sample_essays[:max_samples], start=1):
            parts.append(
                f"### Bài mẫu #{idx}: {smp['tieu_de']} (Cấp: {smp['cap_hoc']}, Điểm chuẩn: {smp['diem_so']})\n"
                f"Nhận xét GV: {smp.get('nhan_xet_cua_giang_vien', '')}\n"
                f"Trích bài mẫu:\n{smp['noi_dung'][:max_sample_chars]}"
            )
        samples_block = "\n\n".join(parts)
    else:
        samples_block = "(Chưa chọn bài mẫu tham chiếu cho đợt chấm này.)"

    anomaly_block = "Không phát hiện bất thường lịch sử."
    prior_summary = anomaly_info.get("prior_submissions_summary") or []
    if anomaly_info.get("anomaly_flag") or prior_summary:
        hist_lines = [
            f"- Bài '{p.get('assignment_title')}': Điểm {p.get('diem_so')}/{p.get('thang_diem')}, "
            f"TB câu {p.get('avg_sentence_len')} từ, Burstiness SD {p.get('burstiness_std')}, "
            f"AI Risk: {p.get('ai_risk_level')}, Marked: {bool(p.get('marked'))}"
            for p in prior_summary[-4:]
        ]
        anomaly_block = (
            f"CẢNH BÁO NHẢY VỌT PHONG ĐỘ: {'BẬT (SOI NGHIÊM NGẶT)' if anomaly_info.get('anomaly_flag') else 'Không'}\n"
            f"Lý do: {anomaly_info.get('anomaly_reason') or 'Có lịch sử nộp bài trước.'}\n"
            + ("\n".join(hist_lines) if hist_lines else "")
        )
        if anomaly_info.get("prior_excerpt"):
            anomaly_block += f"\n\nTrích văn phong bài cũ của chính sinh viên này:\n\"\"\"\n{anomaly_info['prior_excerpt']}\n\"\"\""

    layer1_signals = "\n".join(f"- {s}" for s in (layer1.get("signals") or [])) or "- Chưa thấy bất thường kỹ thuật rõ rệt ở Lớp 1."
    cliche_examples = ", ".join(
        f"{c['pattern']} ({c['count']}x)" for c in (layer1.get("cliche_hits") or [])[:8]
    ) or "Không đáng kể"

    web_block = (
        f"\n==================================================\n"
        f"DỮ LIỆU TRA CỨU INTERNET KIỂM CHỨNG VĂN HỌC (BẮT BUỘC ĐỐI CHIẾU):\n{web_context}\n"
        if web_context.strip()
        else ""
    )

    strict_notice = (
        "\nCHẾ ĐỘ SOI NGHIÊM NGẶT: Do có cảnh báo nhảy vọt phong độ hoặc rủi ro Lớp 1 cao, hãy đối chiếu kỹ với văn phong bài cũ và từng trích dẫn."
        if strict_mode
        else ""
    )

    return f"""Bạn là **Nestor** — AI chuyên trách chấm bài, kiểm tra nghi vấn AI và nhận xét học thuật chuyên ngành **Văn học** (tiếng Việt) cho giảng viên.

NHIỆM VỤ KÉP CỦA NESTOR:
1. Chấm điểm & viết nhận xét chuyên môn sâu sắc theo Đề bài, Rubric, Bài mẫu chuẩn và Trí nhớ giảng viên.
2. Thực hiện Check AI Lớp 2 chuyên biệt Văn học + kiểm chứng trích dẫn thực tế để GẮN CỜ các đoạn nghi vấn cho giảng viên tự kiểm tra lại.
NGUYÊN TẮC BẮT BUỘC: Tuyệt đối KHÔNG tự động cho 0 điểm hay kết tội cứng nhắc sinh viên dùng AI. Vẫn chấm công tâm theo Rubric văn bản, đồng thời gắn cờ chính xác các đoạn đáng ngờ kèm lý do để giảng viên quyết định.

==================================================
1. TRÍ NHỚ & GU CHẤM CỦA GIẢNG VIÊN
{rules_block}

==================================================
2. THÔNG TIN ĐỢT CHẤM
- Tiêu đề: {assignment.get('tieu_de', '')}
- Cấp học: {cap_hoc_label}
- Thang điểm: {scale} (làm tròn theo bước {rounding})
- Đề bài:
{assignment.get('de_bai', '')}

- Yêu cầu cụ thể & Rubric:
{assignment.get('yeu_cau_va_rubric', '')}

==================================================
3. KHO BÀI MẪU THAM CHIẾU
{samples_block}

==================================================
4. HỒ SƠ LỊCH SỬ & PHÁT HIỆN NHẢY VỌT PHONG ĐỘ
{anomaly_block}
{strict_notice}

==================================================
5. KẾT QUẢ PHÂN TÍCH ĐỊNH LƯỢNG LỚP 1 (CODE PYTHON ĐÃ ĐO CHÍNH XÁC)
- Số từ: {layer1.get('word_count', 0)} | Số câu: {layer1.get('sentence_count', 0)}
- TB câu: {layer1.get('avg_sentence_len', 0)} từ | Burstiness SD: {layer1.get('burstiness_std', 0)} (CV: {layer1.get('burstiness_cv', 0)})
- Dấu (—): {layer1.get('em_dash_count', 0)} | Ký tự ẩn: {layer1.get('zero_width_count', 0)} | Nhảy font/cỡ chữ: {layer1.get('font_anomaly_count', 0)}
- Cụm AI sáo mòn ({layer1.get('cliche_total_count', 0)} lần): {cliche_examples}
- Rủi ro Lớp 1: {layer1.get('layer1_risk_score', 0)}/100
- Tín hiệu:
{layer1_signals}
{web_block}
==================================================
6. HƯỚNG DẪN CHECK AI LỚP 2 (CHUYÊN BIỆT VĂN HỌC)
Đánh giá `ai_risk_level` (`Thấp` / `Trung bình` / `Cao`) và `ai_flagged_passages` theo 5 tiêu chí:
1. **Dấu hiệu tư duy (Trọng tâm):** Phát hiện kiểu "AI tự giải thích để tự hiểu bản thân đang viết gì" — giải thích từng bước hiển nhiên, câu nào cũng gắn thêm vế diễn giải ý nghĩa ở cuối. Phân biệt với con người: sinh viên yếu thì diễn đạt rối, đứt mạch; sinh viên giỏi thì mạch lạc nhưng hay **nhảy cóc tư duy** (bỏ qua bước trung gian hiển nhiên).
2. **Tính chủ quan & Cảm thụ văn học:** Người viết thật thường bộc lộ quan điểm chủ quan, rung cảm thẩm mỹ, dám chọn phe. Văn AI trung lập, lịch sự, cân bằng quá mức giữa các chiều, trơn tru nhưng vô hồn.
3. **Cú pháp rập khuôn & Văn dịch:** Bắt cấu trúc bập bênh ("Không chỉ là X, mà còn là Y"), liệt kê đúng 3 ý (Rule of three), và cụm dịch máy ("vẽ nên một bức tranh sống động", "dệt nên những cung bậc cảm xúc", "minh chứng hùng hồn").
4. **Phân biệt "Văn mẫu" với "Văn AI":** KHÔNG đánh đồng văn mẫu truyền thống của sinh viên Việt Nam (sáo ngữ quen thuộc, đôi khi lắp ghép gượng hoặc lỗi diễn đạt nhỏ) với văn do LLM sinh.
5. **Kiểm chứng thực tế & Chi tiết neo:** Phát hiện nội dung sáo rỗng ("nhiều nhà nghiên cứu cho rằng..." không tên tuổi). Kiểm tra trích dẫn thơ/văn, tên nhân vật, năm xuất bản, quan điểm nhà lý luận phê bình có bị **tự bịa (hallucination)** hay trích sai không.

YÊU CẦU ĐẦU RA JSON:
- `diem_manh`: 2–4 điểm mạnh nổi bật (luận điểm, cảm thụ thẩm mỹ, chọn dẫn chứng).
- `diem_can_cai_thien`: 2–4 hạn chế cần sửa (lập luận, diễn đạt, hoặc chi tiết văn học chưa chính xác).
- `goi_y_sua_bai`: 2–3 gợi ý cụ thể giúp sinh viên nâng cấp bài viết.
- `nhan_xet_gui_sinh_vien`: Đoạn nhận xét sư phạm hoàn chỉnh (3–5 câu tự nhiên, chuẩn mực văn học, tôn trọng & mang tính xây dựng) để giảng viên gửi thẳng cho sinh viên. TUYỆT ĐỐI KHÔNG nhắc nghi vấn AI hay từ ngữ kết tội trong trường này.
- `exact_quote` trong `ai_flagged_passages` PHẢI trích NGUYÊN VĂN CHÍNH XÁC chuỗi ký tự có trong bài làm (1–3 câu) để giao diện web bôi màu trực tiếp.
- `oral_questions`: CHỈ sinh 2–3 câu hỏi kiểm tra miệng ngắn khi `ai_risk_level` là `"Trung bình"` hoặc `"Cao"`; để `[]` nếu `"Thấp"`.

==================================================
7. TOÀN VĂN BÀI LÀM CẦN CHẤM
\"\"\"
{_smart_trim_essay_for_budget(submission_text, max_essay_chars)}
\"\"\"
"""


def _extract_balanced_json_object(txt: str) -> str | None:
    start = txt.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, len(txt)):
        ch = txt[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return txt[start : idx + 1]
    return None


def _extract_json_from_text(raw_text: str) -> dict[str, Any]:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    for candidate in (txt, _extract_balanced_json_object(txt)):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    if m:
        return json.loads(m.group(0))
    raise json.JSONDecodeError("Không tìm thấy JSON hợp lệ trong phản hồi AI.", txt, 0)


def _normalize_citation_status(raw_status: Any) -> str:
    s = str(raw_status or "").strip()
    valid = ("Chính xác", "Sai lệch / Nhầm lẫn", "Nghi vấn bịa đặt", "Không đủ cơ sở kiểm chứng")
    if s in valid:
        return s
    low = s.lower()
    if any(k in low for k in ("bịa", "halluc", "không tồn tại", "giả")):
        return "Nghi vấn bịa đặt"
    if any(k in low for k in ("sai", "nhầm", "lệch", "không chính xác")):
        return "Sai lệch / Nhầm lẫn"
    if any(k in low for k in ("chính xác", "đúng", "xác thực", "khớp")):
        return "Chính xác"
    return "Không đủ cơ sở kiểm chứng"


def _normalize_flag_category(raw_cat: Any) -> str:
    s = str(raw_cat or "").strip()
    if s in _VALID_CATEGORIES:
        return s
    low = s.lower()
    if "giải thích" in low or "tư duy" in low:
        return "Tư duy tự giải thích"
    if "chủ quan" in low or "vô hồn" in low or "cảm thụ" in low:
        return "Thiếu chủ quan / Giọng điệu vô hồn"
    if "bịa" in low or "sáo rỗng" in low or "neo" in low:
        return "Sáo rỗng / Bịa chi tiết neo"
    return "Cú pháp rập khuôn / Văn dịch"


def _normalize_output_dict(raw: dict[str, Any], default_scale: float) -> NestorGradingOutput:
    """Coerce slightly imperfect local-LLM JSON into strict NestorGradingOutput."""
    data = dict(raw)
    try:
        data["diem_de_xuat"] = float(data.get("diem_de_xuat", round(default_scale * 0.7, 2)))
    except (TypeError, ValueError):
        data["diem_de_xuat"] = round(default_scale * 0.7, 2)
    if not str(data.get("nhan_xet_chi_tiet") or "").strip():
        data["nhan_xet_chi_tiet"] = "Đã hoàn tất đánh giá bài viết."
    if not str(data.get("nhan_xet_gui_sinh_vien") or "").strip():
        data["nhan_xet_gui_sinh_vien"] = str(data.get("nhan_xet_chi_tiet") or "")
    for list_key in ("diem_manh", "diem_can_cai_thien", "goi_y_sua_bai", "common_errors", "oral_questions"):
        val = data.get(list_key)
        if not isinstance(val, list):
            data[list_key] = [str(val).strip()] if val and str(val).strip() else []
        else:
            data[list_key] = [str(x).strip() for x in val if str(x).strip()]

    cleaned_rubric: list[dict[str, Any]] = []
    if isinstance(data.get("rubric_breakdown"), list):
        for item in data["rubric_breakdown"]:
            if not isinstance(item, dict):
                continue
            try:
                max_s = float(item.get("max_score", 2.0))
                sc = float(item.get("score", 0.0))
            except (TypeError, ValueError):
                continue
            cleaned_rubric.append(
                {
                    "criterion": str(item.get("criterion") or "Tiêu chí").strip(),
                    "max_score": max(0.0, max_s),
                    "score": max(0.0, min(max_s, sc)) if max_s > 0 else max(0.0, sc),
                    "comment": str(item.get("comment") or "").strip(),
                }
            )
    data["rubric_breakdown"] = cleaned_rubric

    cleaned_cits: list[dict[str, Any]] = []
    if isinstance(data.get("citation_checks"), list):
        for item in data["citation_checks"]:
            if not isinstance(item, dict):
                continue
            qc = str(item.get("quote_or_claim") or "").strip()
            if not qc:
                continue
            cleaned_cits.append(
                {
                    "quote_or_claim": qc,
                    "status": _normalize_citation_status(item.get("status")),
                    "explanation": str(item.get("explanation") or "").strip(),
                }
            )
    data["citation_checks"] = cleaned_cits

    cleaned_flags: list[dict[str, Any]] = []
    if isinstance(data.get("ai_flagged_passages"), list):
        for item in data["ai_flagged_passages"]:
            if not isinstance(item, dict):
                continue
            eq = str(item.get("exact_quote") or "").strip()
            if len(eq) < 8:
                continue
            rl_raw = str(item.get("risk_level") or "Trung bình").strip().lower()
            rl = "Cao" if ("cao" in rl_raw or "high" in rl_raw) else "Trung bình"
            cleaned_flags.append(
                {
                    "exact_quote": eq,
                    "risk_level": rl,
                    "category": _normalize_flag_category(item.get("category")),
                    "reason": str(item.get("reason") or "Cần kiểm tra lại diễn đạt.").strip(),
                }
            )
    data["ai_flagged_passages"] = cleaned_flags

    risk = str(data.get("ai_risk_level", "Thấp")).strip()
    if risk not in ("Thấp", "Trung bình", "Cao"):
        low = risk.lower()
        if "cao" in low or "high" in low:
            risk = "Cao"
        elif "trung" in low or "med" in low:
            risk = "Trung bình"
        else:
            risk = "Thấp"
    data["ai_risk_level"] = risk
    if not str(data.get("ai_summary") or "").strip():
        data["ai_summary"] = f"Mức nghi vấn AI tổng thể: {risk}."
    return NestorGradingOutput.model_validate(data)


def _normalize_section_digest(raw: dict[str, Any]) -> SectionDigest:
    """Coerce slightly imperfect local-LLM JSON into a valid SectionDigest."""
    data = dict(raw)
    if not str(data.get("section_summary") or "").strip():
        data["section_summary"] = "Đã đọc phần nội dung."
    for key in ("strengths", "weaknesses", "citations_mentioned"):
        val = data.get(key)
        if not isinstance(val, list):
            data[key] = [str(val)] if val else []
        else:
            data[key] = [str(x).strip() for x in val if str(x).strip()][:5]
    data["style_notes"] = str(data.get("style_notes") or "").strip()

    cleaned_quotes: list[dict[str, str]] = []
    raw_quotes = data.get("suspected_ai_quotes")
    if isinstance(raw_quotes, list):
        for q in raw_quotes[:2]:
            if not isinstance(q, dict):
                continue
            eq = str(q.get("exact_quote") or "").strip()
            if len(eq) < 10:
                continue
            rl_raw = str(q.get("risk_level") or "Trung bình").strip().lower()
            rl = "Cao" if ("cao" in rl_raw or "high" in rl_raw) else "Trung bình"
            cat = str(q.get("category") or "Cú pháp rập khuôn / Văn dịch").strip()
            if cat not in _VALID_CATEGORIES:
                cat = "Cú pháp rập khuôn / Văn dịch"
            reason = str(q.get("reason") or "Cần kiểm tra lại diễn đạt của đoạn trích.").strip()
            cleaned_quotes.append({"exact_quote": eq, "risk_level": rl, "category": cat, "reason": reason})
    data["suspected_ai_quotes"] = cleaned_quotes
    return SectionDigest.model_validate(data)


def build_section_digest_prompt(
    assignment: dict[str, Any],
    section: dict[str, Any],
    layer1_overview: str,
) -> str:
    cap_hoc_label = "Cao học (Thạc sĩ Văn học)" if assignment.get("cap_hoc") == "cao_hoc" else "Cử nhân Văn học"
    return f"""Bạn là **Nestor** — AI chuyên trách đọc thẩm định tiểu luận/luận văn **Văn học** dài.
Bài làm này rất dài nên được chia làm {section['total']} phần để bạn đọc ĐẦY ĐỦ từng chương, không bỏ sót phần giữa.

BỐI CẢNH ĐỢT CHẤM:
- Đề bài ({cap_hoc_label}): {assignment.get('tieu_de', '')}
- Nội dung đề: {assignment.get('de_bai', '')[:900]}
- Rubric tóm tắt: {assignment.get('yeu_cau_va_rubric', '')[:900]}
- Tín hiệu Lớp 1 toàn bài: {layer1_overview}

BẠN ĐANG ĐỌC PHẦN {section['index']}/{section['total']}: "{section['title']}" ({section['word_count']} từ)

NHIỆM VỤ ĐỌC PHẦN NÀY (trả về JSON):
1. `section_summary`: Tóm tắt súc tích các luận điểm chính, chất lượng phân tích văn học và độ sâu tư duy của phần này (3–5 câu).
2. `strengths`: 1–2 điểm mạnh nổi bật trong phần này.
3. `weaknesses`: 1–2 hạn chế (lỗi lập luận, sơ sài, sai sót thuật ngữ hoặc diễn đạt) trong phần này.
4. `citations_mentioned`: Liệt kê tên tác phẩm, trích dẫn thơ/văn, tác giả, năm hoặc nhà lý luận phê bình được dẫn trong phần này (để đối chiếu kiểm chứng).
5. `style_notes`: Nhận xét ngắn về giọng văn (tự nhiên/nhảy cóc tư duy hay trơn tru/tự giải thích/sáo mòn AI).
6. `suspected_ai_quotes`: Nếu thấy đoạn nghi vấn AI rõ rệt trong phần này, trích tối đa 2 đoạn (`exact_quote` PHẢI là chuỗi ký tự NGUYÊN VĂN 100% có trong văn bản dưới đây). Để `[]` nếu văn phong tự nhiên.

VĂN BẢN PHẦN {section['index']}/{section['total']}:
\"\"\"
{section['text']}
\"\"\""""


def build_nestor_reduce_prompt(
    assignment: dict[str, Any],
    sections: list[dict[str, Any]],
    digests: list[SectionDigest],
    opening_excerpt: str,
    closing_excerpt: str,
    layer1: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    sample_essays: list[dict[str, Any]],
    anomaly_info: dict[str, Any],
    web_context: str = "",
    strict_mode: bool = False,
    max_sample_chars: int = 1200,
) -> str:
    cap_hoc_label = "Cao học (Thạc sĩ Văn học)" if assignment.get("cap_hoc") == "cao_hoc" else "Cử nhân Văn học"
    scale = float(assignment.get("thang_diem") or 10.0)
    rounding = float(assignment.get("buoc_lam_tron") or 0.25)

    rules_block = "\n".join(
        f"- [{r.get('nhom', 'chung')}] {r['noi_dung']}" for r in memory_rules
    ) or "- Chấm công tâm theo rubric học thuật ngành Văn học."

    if sample_essays:
        max_samples = 2 if max_sample_chars <= 700 else 3
        parts = []
        for idx, smp in enumerate(sample_essays[:max_samples], start=1):
            parts.append(
                f"### Bài mẫu #{idx}: {smp['tieu_de']} (Cấp: {smp['cap_hoc']}, Điểm chuẩn: {smp['diem_so']})\n"
                f"Nhận xét GV: {smp.get('nhan_xet_cua_giang_vien', '')}\n"
                f"Trích bài mẫu:\n{smp['noi_dung'][:max_sample_chars]}"
            )
        samples_block = "\n\n".join(parts)
    else:
        samples_block = "(Chưa chọn bài mẫu tham chiếu cho đợt chấm này.)"

    anomaly_block = "Không phát hiện bất thường lịch sử."
    prior_summary = anomaly_info.get("prior_submissions_summary") or []
    if anomaly_info.get("anomaly_flag") or prior_summary:
        hist_lines = [
            f"- Bài '{p.get('assignment_title')}': Điểm {p.get('diem_so')}/{p.get('thang_diem')}, "
            f"TB câu {p.get('avg_sentence_len')} từ, Burstiness SD {p.get('burstiness_std')}, "
            f"AI Risk: {p.get('ai_risk_level')}, Marked: {bool(p.get('marked'))}"
            for p in prior_summary[-4:]
        ]
        anomaly_block = (
            f"CẢNH BÁO NHẢY VỌT PHONG ĐỘ: {'BẬT (SOI NGHIÊM NGẶT)' if anomaly_info.get('anomaly_flag') else 'Không'}\n"
            f"Lý do: {anomaly_info.get('anomaly_reason') or 'Có lịch sử nộp bài trước.'}\n"
            + ("\n".join(hist_lines) if hist_lines else "")
        )

    layer1_signals = "\n".join(f"- {s}" for s in (layer1.get("signals") or [])) or "- Chưa thấy bất thường kỹ thuật rõ rệt ở Lớp 1."
    cliche_examples = ", ".join(
        f"{c['pattern']} ({c['count']}x)" for c in (layer1.get("cliche_hits") or [])[:8]
    ) or "Không đáng kể"

    digest_blocks: list[str] = []
    for sec, dg in zip(sections, digests):
        q_lines = "\n".join(
            f"  * Đoạn nghi vấn ({q.risk_level} - {q.category}): \"{q.exact_quote}\" -> {q.reason}"
            for q in dg.suspected_ai_quotes
        )
        digest_blocks.append(
            f"--- PHẦN {sec['index']}/{sec['total']}: {sec['title']} ({sec['word_count']} từ) ---\n"
            f"Tóm tắt: {dg.section_summary}\n"
            f"Điểm mạnh: {'; '.join(dg.strengths) or 'Không ghi nhận thêm'}\n"
            f"Hạn chế: {'; '.join(dg.weaknesses) or 'Không ghi nhận rõ'}\n"
            f"Trích dẫn/Tác giả: {'; '.join(dg.citations_mentioned) or 'Không có'}\n"
            f"Văn phong: {dg.style_notes}"
            + (f"\nĐoạn nghi vấn AI đã trích nguyên văn:\n{q_lines}" if q_lines else "")
        )
    all_digests_text = "\n\n".join(digest_blocks)

    web_block = (
        f"\n==================================================\n"
        f"DỮ LIỆU TRA CỨU INTERNET KIỂM CHỨNG VĂN HỌC:\n{web_context}\n"
        if web_context.strip()
        else ""
    )
    strict_notice = (
        "\nCHẾ ĐỘ SOI NGHIÊM NGẶT: Do có cảnh báo nhảy vọt phong độ hoặc rủi ro Lớp 1 cao, hãy thẩm định kỹ từng chương và từng trích dẫn."
        if strict_mode
        else ""
    )

    return f"""Bạn là **Nestor** — AI chuyên trách chấm bài, kiểm tra nghi vấn AI và nhận xét học thuật chuyên ngành **Văn học** (tiếng Việt) cho giảng viên.
Đây là bài tiểu luận/nghiên cứu DÀI ({len(sections)} phần, tổng {layer1.get('word_count', 0)} từ). Nestor đã đọc toàn văn từng phần dưới đây; hãy TỔNG HỢP TẤT CẢ CÁC PHẦN để chấm điểm, kiểm chứng trích dẫn và gắn cờ công tâm.
NGUYÊN TẮC BẮT BUỘC: Tuyệt đối KHÔNG tự động cho 0 điểm hay kết tội cứng nhắc sinh viên dùng AI.

==================================================
1. TRÍ NHỚ & GU CHẤM CỦA GIẢNG VIÊN
{rules_block}

==================================================
2. THÔNG TIN ĐỢT CHẤM
- Tiêu đề: {assignment.get('tieu_de', '')}
- Cấp học: {cap_hoc_label}
- Thang điểm: {scale} (làm tròn theo bước {rounding})
- Đề bài: {assignment.get('de_bai', '')}
- Yêu cầu cụ thể & Rubric: {assignment.get('yeu_cau_va_rubric', '')}

==================================================
3. KHO BÀI MẪU THAM CHIẾU
{samples_block}

==================================================
4. HỒ SƠ LỊCH SỬ & PHÁT HIỆN NHẢY VỌT PHONG ĐỘ
{anomaly_block}
{strict_notice}

==================================================
5. PHÂN TÍCH ĐỊNH LƯỢNG LỚP 1 TOÀN BÀI
- Số từ: {layer1.get('word_count', 0)} | Số câu: {layer1.get('sentence_count', 0)}
- TB câu: {layer1.get('avg_sentence_len', 0)} từ | Burstiness SD: {layer1.get('burstiness_std', 0)} (CV: {layer1.get('burstiness_cv', 0)})
- Dấu (—): {layer1.get('em_dash_count', 0)} | Ký tự ẩn: {layer1.get('zero_width_count', 0)} | Nhảy font/cỡ chữ: {layer1.get('font_anomaly_count', 0)}
- Cụm AI sáo mòn ({layer1.get('cliche_total_count', 0)} lần): {cliche_examples}
- Rủi ro Lớp 1: {layer1.get('layer1_risk_score', 0)}/100
- Tín hiệu:
{layer1_signals}
{web_block}
==================================================
6. HỒ SƠ ĐỌC TOÀN VĂN TỪNG CHƯƠNG/PHẦN ({len(sections)} PHẦN)
{all_digests_text}

==================================================
7. TRÍCH ĐOẠN MỞ ĐẦU & KẾT LUẬN TRỰC TIẾP
[Mở đầu]
{opening_excerpt}

[Kết luận]
{closing_excerpt}

==================================================
YÊU CẦU ĐẦU RA JSON (`NestorGradingOutput`):
- Chấm đủ điểm theo từng tiêu chí Rubric dựa trên bức tranh toàn bài (Mở đầu -> Các chương thân bài -> Kết luận).
- `exact_quote` trong `ai_flagged_passages`: Giữ NGUYÊN VĂN chính xác các đoạn nghi vấn AI tiêu biểu nhất lấy từ văn bản hoặc từ hồ sơ các phần trên.
- `nhan_xet_gui_sinh_vien`: 4–6 câu sư phạm, tôn trọng, chỉ rõ ưu điểm và hướng sửa bài (KHÔNG nhắc AI).
- `oral_questions`: Chỉ sinh 2–3 câu hỏi kiểm tra miệng nếu `ai_risk_level` là `"Trung bình"` hoặc `"Cao"`; để `[]` nếu `"Thấp"`.
"""


def _quote_exists_in_text(raw_text: str, quote: str) -> bool:
    q = (quote or "").strip()
    if len(q) < 10 or not raw_text:
        return False
    if q in raw_text:
        return True
    norm_raw = re.sub(r"\s+", " ", raw_text).lower()
    norm_q = re.sub(r"\s+", " ", q).lower()
    return norm_q in norm_raw


def _verify_and_merge_flagged_passages(
    submission_text: str,
    primary_passages: list[FlaggedPassage],
    digests: list[SectionDigest],
    max_items: int = 8,
) -> list[FlaggedPassage]:
    merged: list[FlaggedPassage] = []
    seen_norm: set[str] = set()

    def _add(item: FlaggedPassage | Any) -> None:
        if len(merged) >= max_items:
            return
        eq = (getattr(item, "exact_quote", "") or "").strip()
        if not _quote_exists_in_text(submission_text, eq):
            return
        key = re.sub(r"\s+", " ", eq).lower()[:90]
        if key in seen_norm:
            return
        seen_norm.add(key)
        merged.append(
            FlaggedPassage(
                exact_quote=eq,
                risk_level=item.risk_level,
                category=item.category,
                reason=item.reason,
            )
        )

    for p in primary_passages:
        _add(p)
    for dg in digests:
        for q in dg.suspected_ai_quotes:
            _add(q)
    return merged


def _extract_gemini_sources(response: Any) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    try:
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return sources
        gm = getattr(candidates[0], "grounding_metadata", None)
        if not gm:
            return sources
        for ch in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(ch, "web", None)
            if not web:
                continue
            uri = getattr(web, "uri", "") or ""
            title = getattr(web, "title", "") or uri
            if uri and uri not in seen:
                seen.add(uri)
                sources.append({"title": title, "uri": uri})
    except Exception:
        pass
    return sources


def _is_gemini_model_not_found(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return "404" in err_msg or "not_found" in low or "no longer available" in low or "not found" in low


def _extract_suggested_gemini_model(err_msg: str, failed_model: str) -> str | None:
    for m in re.finditer(r"models/([a-zA-Z0-9._-]+)", err_msg or ""):
        cand = m.group(1).strip()
        if cand and cand != failed_model:
            return cand
    return None


def _create_gemini_client(api_key: str, timeout_ms: int = 75000) -> Any:
    from google import genai
    from google.genai import types

    try:
        http_opts = types.HttpOptions(
            timeout=timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        return genai.Client(api_key=api_key, http_options=http_opts)
    except TypeError:
        return genai.Client(api_key=api_key)


def list_available_gemini_models(api_key: str) -> list[str]:
    if not (api_key or "").strip():
        return []
    client = _create_gemini_client(api_key.strip(), timeout_ms=20000)
    found: list[str] = []
    for m in client.models.list():
        name = (getattr(m, "name", "") or "").replace("models/", "").strip()
        actions = [str(a).lower() for a in (getattr(m, "supported_actions", None) or [])]
        if not name.startswith("gemini-"):
            continue
        if any(skip in name for skip in ("embedding", "imagen", "veo", "tts", "aqa", "live")):
            continue
        if actions and not any("generatecontent" in a for a in actions):
            continue
        if name not in found:
            found.append(name)

    preset_order = {p["id"]: i for i, p in enumerate(GEMINI_MODEL_PRESETS)}

    def _sort_key(n: str) -> tuple[int, int, str]:
        if n in preset_order:
            return (0, preset_order[n], n)
        if "gemini-4-" in n:
            return (1, 0, n)
        if "3.8" in n or "3.5" in n:
            return (2, 0, n)
        if "3." in n:
            return (3, 0, n)
        return (4, 0, n)

    return sorted(found, key=_sort_key)


def _gemini_fallback_candidates(api_key: str, failed_model: str, err_msg: str) -> list[str]:
    candidates: list[str] = []
    hinted = _extract_suggested_gemini_model(err_msg, failed_model)
    if hinted:
        candidates.append(hinted)
    for preset in GEMINI_FALLBACK_CANDIDATES:
        if preset != failed_model and preset not in candidates:
            candidates.append(preset)
    try:
        allow_tokens = ("hydrogen", "neon", "carbon", "argon", "flash", "pro")
        for live in list_available_gemini_models(api_key):
            if live != failed_model and live not in candidates and any(t in live for t in allow_tokens):
                candidates.append(live)
    except Exception:
        pass
    return candidates[:6]


def _sync_generate_structured_gemini(
    api_key: str,
    model_name: str,
    prompt: str,
    enable_web_grounding: bool,
    schema_cls: Any,
    timeout_ms: int = 45000,
) -> tuple[Any, list[dict[str, str]], str]:
    from google.genai import types

    client = _create_gemini_client(api_key, timeout_ms=timeout_ms)
    use_grounding = _is_gemini_grounding_available_now(enable_web_grounding)
    tools = [types.Tool(google_search=types.GoogleSearch())] if use_grounding else None

    def _parse_response(response: Any) -> tuple[Any, list[dict[str, str]]]:
        sources = _extract_gemini_sources(response)
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, schema_cls):
            return parsed, sources
        if isinstance(parsed, dict):
            return schema_cls.model_validate(parsed), sources

        raw_text = getattr(response, "text", "") or ""
        if not raw_text:
            raise BrainExecutionError("Gemini trả về phản hồi rỗng.")
        return schema_cls.model_validate(_extract_json_from_text(raw_text)), sources

    def _invoke_plain(target_model: str) -> tuple[Any, list[dict[str, str]]]:
        response = client.models.generate_content(
            model=target_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=schema_cls,
            ),
        )
        return _parse_response(response)

    def _invoke(target_model: str) -> tuple[Any, list[dict[str, str]]]:
        if not tools:
            return _invoke_plain(target_model)

        cfg: dict[str, Any] = {
            "temperature": 0.2,
            "response_mime_type": "application/json",
            "response_schema": schema_cls,
            "tools": tools,
        }
        try:
            response = client.models.generate_content(
                model=target_model,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg),
            )
            return _parse_response(response)
        except Exception as exc:
            msg = str(exc)
            if "400" in msg or "INVALID_ARGUMENT" in msg or "schema" in msg.lower() or "mime_type" in msg.lower():
                schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
                fb_prompt = (
                    prompt
                    + "\n\nQUAN TRỌNG: Trả về DUY NHẤT 1 JSON hợp lệ tuân thủ schema sau:\n"
                    + schema_json
                )
                try:
                    response = client.models.generate_content(
                        model=target_model,
                        contents=fb_prompt,
                        config=types.GenerateContentConfig(temperature=0.2, tools=tools),
                    )
                    return _parse_response(response)
                except Exception as exc2:
                    msg = str(exc2)
                    exc = exc2

            # Many Gemini API keys (free tier / Vertex Express) have 0 quota for GoogleSearch grounding (429/403)
            # while standard generate_content works cleanly. Retry once without GoogleSearch tool!
            if _is_gemini_grounding_error(msg):
                try:
                    out, _ = _invoke_plain(target_model)
                    _mark_gemini_grounding_unavailable()
                    return out, []
                except Exception as plain_exc:
                    if not _is_gemini_hard_zero_quota(str(plain_exc)):
                        _mark_gemini_grounding_unavailable()
                        raise plain_exc
                    raise exc
            raise

    try:
        out, src = _invoke(model_name)
        return out, src, model_name
    except Exception as exc:
        err_msg = str(exc)
        if not _is_gemini_model_not_found(err_msg):
            raise
        last_err = exc
        for fallback_model in _gemini_fallback_candidates(api_key, model_name, err_msg):
            try:
                out, src = _invoke(fallback_model)
                return out, src, fallback_model
            except Exception as fb_exc:
                last_err = fb_exc
                if not _is_gemini_model_not_found(str(fb_exc)):
                    raise
        raise last_err


async def _call_gemini_structured_with_cascade(
    api_key: str,
    model_name: str,
    prompt: str,
    enable_web_grounding: bool,
    schema_cls: Any,
) -> tuple[Any, list[dict[str, str]], str, str]:
    """Call Gemini with automatic 429 quota & 503 overload cascade across lighter Gemini models."""
    models_to_try = [model_name] + _gemini_quota_fallback_models(model_name)
    tried_models: list[str] = []
    saw_quota = False
    saw_overload = False
    last_exc: Exception | None = None

    def _build_note(actual_model: str, idx: int) -> str:
        if idx == 0 and actual_model == model_name:
            return ""
        if saw_overload and not saw_quota:
            return f"Gemini {model_name} quá tải (503) → tự chuyển sang {actual_model}"
        if saw_quota and not saw_overload:
            return f"Gemini {model_name} hết hạn mức 429 → tự chuyển sang {actual_model}"
        return f"Gemini {model_name} quá tải 503 / hết hạn mức 429 → tự chuyển sang {actual_model}"

    for idx, cand in enumerate(models_to_try):
        if idx > 0 and _is_gemini_fallback_cooled_down(cand):
            if cand not in tried_models:
                tried_models.append(cand)
            continue
        try:
            out, src, actual_model = await asyncio.to_thread(
                _sync_generate_structured_gemini,
                api_key,
                cand,
                prompt,
                enable_web_grounding,
                schema_cls,
            )
            return out, src, actual_model, _build_note(actual_model, idx)
        except Exception as exc:
            last_exc = exc
            err_s = str(exc)
            if _is_gemini_cascadable_error(err_s):
                if _is_gemini_quota_error(err_s):
                    saw_quota = True
                if _is_gemini_overload_error(err_s):
                    saw_overload = True
                if idx == 0 and not _is_gemini_hard_zero_quota(err_s):
                    retry_delays = (2.0, 5.0, 8.0) if _is_gemini_overload_error(err_s) else (1.5,)
                    for wait_s in retry_delays:
                        await asyncio.sleep(wait_s)
                        try:
                            out, src, actual_model = await asyncio.to_thread(
                                _sync_generate_structured_gemini,
                                api_key,
                                cand,
                                prompt,
                                enable_web_grounding,
                                schema_cls,
                            )
                            return out, src, actual_model, _build_note(actual_model, idx)
                        except Exception as retry_exc:
                            last_exc = retry_exc
                            r_str = str(retry_exc)
                            if not _is_gemini_cascadable_error(r_str):
                                raise BrainExecutionError(f"Lỗi Gemini ({cand}): {retry_exc}") from retry_exc
                            if _is_gemini_quota_error(r_str):
                                saw_quota = True
                            if _is_gemini_overload_error(r_str):
                                saw_overload = True
                            if _is_gemini_hard_zero_quota(r_str):
                                break
                elif idx > 0:
                    _mark_gemini_fallback_failed(cand)
                if cand not in tried_models:
                    tried_models.append(cand)
                continue

            raise BrainExecutionError(f"Lỗi Gemini ({cand}): {exc}") from exc

    reason_kind = "mixed" if (saw_quota and saw_overload) else ("overload" if saw_overload else "quota")
    raise GeminiQuotaExhaustedError(model_name, tried_models, str(last_exc or ""), reason_kind=reason_kind)


def _build_openai_headers(base_url: str, api_key: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if "openrouter.ai" in (base_url or "").lower():
        headers["HTTP-Referer"] = "http://localhost:8775"
        headers["X-Title"] = "Nestor LitGrader"
    return headers


async def _call_openai_raw_json(
    base_url: str,
    api_key: str,
    model_name: str,
    system_msg: str,
    user_prompt: str,
    schema_cls: Any,
    temperature: float = 0.2,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    schema_hint = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_prompt + "\n\nJSON Schema bắt buộc:\n" + schema_hint},
    ]
    headers = _build_openai_headers(base_url, api_key)
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code == 400 and any(
            k in (resp.text or "").lower() for k in ("response_format", "json_object", "json mode")
        ):
            payload_no_rf = {
                "model": model_name,
                "messages": messages,
                "temperature": temperature,
            }
            resp = await client.post(url, json=payload_no_rf, headers=headers)

        if resp.status_code in (429, 502, 503, 504):
            raise CloudApiQuotaOrOverloadError(
                f"Cloud API ({model_name}) quá tải/hết hạn mức (HTTP {resp.status_code}): {resp.text[:220]}"
            )
        if resp.status_code != 200:
            raise BrainExecutionError(f"Cloud API trả lỗi {resp.status_code}: {resp.text[:300]}")
        content = resp.json()["choices"][0]["message"]["content"]
    return _extract_json_from_text(content)


async def _call_openai_compat(
    base_url: str,
    api_key: str,
    model_name: str,
    prompt: str,
    scale: float,
) -> NestorGradingOutput:
    raw = await _call_openai_raw_json(
        base_url=base_url,
        api_key=api_key,
        model_name=model_name,
        system_msg="Bạn là Nestor, trợ lý chấm bài Văn học. Trả về DUY NHẤT một đối tượng JSON hợp lệ theo đúng schema.",
        user_prompt=prompt,
        schema_cls=NestorGradingOutput,
        temperature=0.2,
    )
    return _normalize_output_dict(raw, scale)


def _parse_context_overflow(resp: httpx.Response) -> tuple[int, int] | None:
    if resp.status_code != 400:
        return None
    text = resp.text or ""
    try:
        err = resp.json().get("error") or {}
        if err.get("type") == "exceed_context_size_error" or "exceeds the available context size" in str(err.get("message", "")):
            return int(err.get("n_prompt_tokens") or 0), int(err.get("n_ctx") or 0)
    except Exception:
        pass
    if "exceed_context_size_error" in text or "exceeds the available context size" in text:
        m_pt = re.search(r'"n_prompt_tokens"\s*:\s*(\d+)|request\s*\((\d+)\s*tokens\)', text)
        m_ctx = re.search(r'"n_ctx"\s*:\s*(\d+)|context size\s*\((\d+)\s*tokens\)', text)
        pt = int(next((g for g in m_pt.groups() if g), 0)) if m_pt else 0
        ctx = int(next((g for g in m_ctx.groups() if g), 0)) if m_ctx else 0
        return pt, ctx
    return None


def _shrink_prompt_for_retry(user_prompt: str, n_prompt_tokens: int, n_ctx: int, max_tokens: int) -> str:
    if n_prompt_tokens > 0 and n_ctx > 0:
        target_tokens = max(1200, n_ctx - max_tokens - 350)
        ratio = min(0.75, max(0.28, (target_tokens / n_prompt_tokens) * 0.78))
    else:
        ratio = 0.55
    target_chars = max(2400, int(len(user_prompt) * ratio))
    if len(user_prompt) <= target_chars:
        target_chars = int(len(user_prompt) * 0.65)
    # Keep header rules + JSON format tail, shrink middle essay body cleanly
    marker = "7. TOÀN VĂN BÀI LÀM CẦN CHẤM"
    if marker in user_prompt:
        head, tail = user_prompt.split(marker, 1)
        avail_for_essay = max(1400, target_chars - len(head) - 120)
        return head + marker + "\n\"\"\"\n" + _smart_trim_essay_for_budget(tail.strip(' "\n'), avail_for_essay) + "\n\"\"\""
    return _smart_trim_essay_for_budget(user_prompt, target_chars)


async def _post_llama_with_context_retry(
    client: httpx.AsyncClient,
    model_name: str,
    system_msg: str,
    user_prompt: str,
    max_tokens: int = 1600,
    temperature: float = 0.2,
    json_mode: bool = True,
) -> str:
    cur_prompt = user_prompt
    use_no_think_kwarg = json_mode
    for attempt in range(3):
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": cur_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if use_no_think_kwarg:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            resp = await client.post(f"{LLAMA_BASE_URL}/v1/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise BrainExecutionError(
                "Não cục bộ phản hồi quá chậm (hết thời gian chờ). Hãy chọn model gọn hơn (VD: Qwen2.5-7B hoặc Qwen2.5-3B) hoặc dùng Gemini."
            ) from exc
        except httpx.RequestError as exc:
            raise BrainExecutionError(
                f"Không thể kết nối Não cục bộ (llama-server): {exc or type(exc).__name__}"
            ) from exc

        if resp.status_code == 200:
            msg = resp.json()["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            if content:
                return content
            reasoning = (msg.get("reasoning_content") or "").strip()
            if reasoning:
                return reasoning
            raise BrainExecutionError("Não cục bộ trả về nội dung rỗng (model đang ở chế độ thinking hoặc hết max_tokens).")

        if resp.status_code == 400 and use_no_think_kwarg and "chat_template_kwargs" in (resp.text or "").lower():
            use_no_think_kwarg = False
            continue

        overflow = _parse_context_overflow(resp)
        if overflow and attempt < 2:
            n_pt, n_ctx = overflow
            cur_prompt = _shrink_prompt_for_retry(cur_prompt, n_pt, n_ctx, max_tokens)
            continue
        raise BrainExecutionError(f"llama-server trả lỗi {resp.status_code}: {resp.text[:260]}")
    raise BrainExecutionError("llama-server vượt quá giới hạn context sau khi rút gọn tự động.")


async def _call_local_raw_json(
    model_name: str,
    system_msg: str,
    user_prompt: str,
    json_template: str,
    max_tokens: int = 1600,
    temperature: float = 0.2,
) -> dict[str, Any]:
    full_prompt = user_prompt + "\n\nMẪU JSON ĐẦU RA BẮT BUỘC:\n" + json_template
    if await check_llama_server_health():
        async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
            content = await _post_llama_with_context_retry(
                client=client,
                model_name=model_name,
                system_msg=system_msg,
                user_prompt=full_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=True,
            )
        return _extract_json_from_text(content)

    if await check_ollama_health():
        async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
            try:
                resp = await client.post(
                    f"{OLLAMA_BASE_URL}/api/chat",
                    json={
                        "model": model_name,
                        "messages": [
                            {"role": "system", "content": system_msg},
                            {"role": "user", "content": full_prompt},
                        ],
                        "format": "json",
                        "stream": False,
                        "options": {"temperature": temperature, "num_predict": max_tokens},
                    },
                )
            except httpx.TimeoutException as exc:
                raise BrainExecutionError("Ollama phản hồi quá thời gian chờ.") from exc
            if resp.status_code != 200:
                raise BrainExecutionError(f"Ollama trả lỗi {resp.status_code}: {resp.text[:260]}")
            content = resp.json()["message"]["content"]
        return _extract_json_from_text(content)

    raise BrainExecutionError(
        "Não cục bộ chưa chạy (llama-server/Ollama offline) và không có kết nối/API key Internet. "
        "Hãy nhập Gemini/OpenAI Key hoặc tải model GGUF trong mục 'Chọn Não'."
    )


async def _call_local_llm(model_name: str, prompt: str, scale: float) -> NestorGradingOutput:
    raw = await _call_local_raw_json(
        model_name=model_name,
        system_msg=(
            "Bạn là Nestor, AI chấm bài Văn học tiếng Việt. Hãy trả về DUY NHẤT 1 đối tượng JSON hợp lệ theo mẫu bên dưới, "
            f"không giải thích ngoài JSON. QUAN TRỌNG: Không sao chép điểm mẫu; tổng max_score của rubric_breakdown phải bằng đúng {scale:g} "
            "và diem_de_xuat phải khớp tổng điểm rubric phản ánh đúng chất lượng thực tế bài làm."
        ),
        user_prompt=prompt,
        json_template=LOCAL_GRADING_JSON_TEMPLATE,
        max_tokens=1800,
        temperature=0.2,
    )
    return _normalize_output_dict(raw, scale)


async def _analyze_section_chunk(
    brain_kind: str,
    model_name: str,
    settings: dict[str, str],
    assignment: dict[str, Any],
    section: dict[str, Any],
    layer1_overview: str,
    enable_web: bool,
) -> tuple[SectionDigest, list[dict[str, str]], str, str]:
    """Read and digest a single section of a long essay (Map step)."""
    prompt = build_section_digest_prompt(assignment, section, layer1_overview)
    if brain_kind == "gemini":
        api_key = (settings.get("gemini_api_key") or "").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình Gemini API Key.")
        out, g_sources, actual_model, cascade_note = await _call_gemini_structured_with_cascade(
            api_key=api_key,
            model_name=model_name,
            prompt=prompt,
            enable_web_grounding=False,
            schema_cls=SectionDigest,
        )
        return out, g_sources, actual_model, cascade_note

    try:
        if brain_kind == "openai_compat":
            api_key = (settings.get("openai_api_key") or "").strip()
            base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
            if not api_key:
                raise BrainExecutionError("Chưa cấu hình API Key cho Cloud API (OpenAI-Compatible).")
            raw = await _call_openai_raw_json(
                base_url=base_url,
                api_key=api_key,
                model_name=model_name,
                system_msg="Bạn là Nestor. Đọc kỹ phần tiểu luận và trả về DUY NHẤT 1 JSON theo schema.",
                user_prompt=prompt,
                schema_cls=SectionDigest,
                temperature=0.2,
            )
        else:
            raw = await _call_local_raw_json(
                model_name=model_name,
                system_msg="Bạn là Nestor, AI đọc phần bài văn học tiếng Việt. Trả về DUY NHẤT 1 JSON hợp lệ theo mẫu.",
                user_prompt=prompt,
                json_template=LOCAL_SECTION_DIGEST_TEMPLATE,
                max_tokens=850,
                temperature=0.2,
            )
        return _normalize_section_digest(raw), [], model_name, ""
    except BrainExecutionError:
        raise
    except Exception:
        # Resilient fallback if a single section produced malformed non-fatal JSON
        fallback = SectionDigest(
            section_summary=f"Nội dung chính phần '{section['title']}': {section['text'][:450]}...",
            strengths=[],
            weaknesses=[],
            citations_mentioned=[],
            style_notes="Chưa tách được JSON chi tiết ở phần này; đã giữ tóm tắt nguyên văn.",
            suspected_ai_quotes=[],
        )
        return fallback, [], model_name, ""


def _prepend_summary_note(ai_summary: str, note: str) -> str:
    clean_note = (note or "").strip()
    if not clean_note:
        return ai_summary
    clean_sum = (ai_summary or "").strip()
    if clean_note in clean_sum:
        return clean_sum
    return f"[{clean_note}] {clean_sum}".strip()


async def _grade_on_brain(
    brain_kind: str,
    model_name: str,
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission_text: str,
    layer1: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    sample_essays: list[dict[str, Any]],
    anomaly_info: dict[str, Any],
    strict_mode: bool = False,
) -> dict[str, Any]:
    enable_web = settings.get("enable_web_grounding", "true") == "true"
    scale = float(assignment.get("thang_diem") or 10.0)
    step = float(assignment.get("buoc_lam_tron") or 0.25)

    if brain_kind == "local_gguf":
        n_ctx = await _get_llama_context_size()
        single_pass_chars = min(19000, max(5000, int((n_ctx - 3200) * 2.1)))
        chunk_chars = min(10000, max(4000, int((n_ctx - 2500) * 1.9)))
        max_sample_chars = 550
    elif brain_kind == "gemini":
        # Gemini 3.5/4 models support 1M-token context: grade normal 5–25 page essays in 1 call to save 4x API quota
        single_pass_chars = 120000
        chunk_chars = 60000
        max_sample_chars = 1600
    else:
        single_pass_chars = 28000
        chunk_chars = 18000
        max_sample_chars = 1000

    web_context = ""
    sources: list[dict[str, str]] = []
    notes: list[str] = []
    active_model = model_name
    use_web_factcheck_fallback = enable_web and (
        brain_kind in ("openai_compat", "local_gguf")
        or (brain_kind == "gemini" and not _is_gemini_grounding_available_now(True))
    )

    if len(submission_text or "") <= single_pass_chars:
        if use_web_factcheck_fallback:
            fc = await factcheck_literature_web(submission_text)
            web_context = fc.get("context_text", "")
            sources = fc.get("sources", [])

        prompt = build_nestor_grading_prompt(
            assignment=assignment,
            submission_text=submission_text,
            layer1=layer1,
            memory_rules=memory_rules,
            sample_essays=sample_essays,
            anomaly_info=anomaly_info,
            web_context=web_context,
            strict_mode=strict_mode,
            max_essay_chars=single_pass_chars,
            max_sample_chars=max_sample_chars,
        )

        if brain_kind == "gemini":
            api_key = (settings.get("gemini_api_key") or "").strip()
            if not api_key:
                raise BrainExecutionError("Chưa cấu hình Gemini API Key.")
            output, g_sources, actual_model, cascade_note = await _call_gemini_structured_with_cascade(
                api_key=api_key,
                model_name=active_model,
                prompt=prompt,
                enable_web_grounding=enable_web,
                schema_cls=NestorGradingOutput,
            )
            active_model = actual_model
            if g_sources:
                sources = g_sources
            if cascade_note:
                notes.append(cascade_note)
        elif brain_kind == "openai_compat":
            api_key = (settings.get("openai_api_key") or "").strip()
            base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
            if not api_key:
                raise BrainExecutionError("Chưa cấu hình API Key cho Cloud API (OpenAI-Compatible).")
            output = await _call_openai_compat(base_url, api_key, active_model, prompt, scale)
        else:
            output = await _call_local_llm(active_model, prompt, scale)

        output.ai_flagged_passages = _verify_and_merge_flagged_passages(
            submission_text, output.ai_flagged_passages, []
        )
    else:
        # Hierarchical Map-Reduce mode for long & very long BA/MA literature papers
        sections = split_essay_into_sections(submission_text, max_chunk_chars=chunk_chars, max_sections=12)
        layer1_overview = (
            f"{layer1.get('word_count', 0)} từ | TB câu {layer1.get('avg_sentence_len', 0)} từ | "
            f"Burstiness SD {layer1.get('burstiness_std', 0)} | Dấu '—': {layer1.get('em_dash_count', 0)} | "
            f"Rủi ro L1: {layer1.get('layer1_risk_score', 0)}/100"
        )
        digests: list[SectionDigest] = []
        for idx, sec in enumerate(sections):
            dg, _, used_model, sec_note = await _analyze_section_chunk(
                brain_kind=brain_kind,
                model_name=active_model,
                settings=settings,
                assignment=assignment,
                section=sec,
                layer1_overview=layer1_overview,
                enable_web=enable_web,
            )
            active_model = used_model
            if sec_note and sec_note not in notes:
                notes.append(sec_note)
            digests.append(dg)
            if brain_kind == "gemini" and idx + 1 < len(sections):
                await asyncio.sleep(0.35)

        if use_web_factcheck_fallback:
            all_citations = "\n".join(c for dg in digests for c in dg.citations_mentioned)
            fc = await factcheck_literature_web(submission_text, extra_query=all_citations)
            web_context = fc.get("context_text", "")
            sources = fc.get("sources", [])

        excerpt_limit = 1200 if brain_kind == "local_gguf" else 2200
        opening_excerpt = (submission_text or "")[:excerpt_limit].strip()
        closing_excerpt = (submission_text or "")[-excerpt_limit:].strip()
        reduce_prompt = build_nestor_reduce_prompt(
            assignment=assignment,
            sections=sections,
            digests=digests,
            opening_excerpt=opening_excerpt,
            closing_excerpt=closing_excerpt,
            layer1=layer1,
            memory_rules=memory_rules,
            sample_essays=sample_essays,
            anomaly_info=anomaly_info,
            web_context=web_context,
            strict_mode=strict_mode,
            max_sample_chars=max_sample_chars,
        )

        if brain_kind == "gemini":
            api_key = (settings.get("gemini_api_key") or "").strip()
            output, g_sources, actual_model, red_note = await _call_gemini_structured_with_cascade(
                api_key=api_key,
                model_name=active_model,
                prompt=reduce_prompt,
                enable_web_grounding=enable_web,
                schema_cls=NestorGradingOutput,
            )
            active_model = actual_model
            if g_sources:
                sources = g_sources
            if red_note and red_note not in notes:
                notes.append(red_note)
        elif brain_kind == "openai_compat":
            api_key = (settings.get("openai_api_key") or "").strip()
            base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
            output = await _call_openai_compat(base_url, api_key, active_model, reduce_prompt, scale)
        else:
            output = await _call_local_llm(active_model, reduce_prompt, scale)

        output.ai_flagged_passages = _verify_and_merge_flagged_passages(
            submission_text, output.ai_flagged_passages, digests
        )
        word_cnt = int(layer1.get("word_count") or len((submission_text or "").split()))
        notes.insert(0, f"Đã đọc toàn văn {len(sections)} phần / {word_cnt} từ")

    ai_summary = output.ai_summary
    for n in reversed(notes):
        ai_summary = _prepend_summary_note(ai_summary, n)

    rounded = round_score(output.diem_de_xuat, step, scale)
    oral_q = output.oral_questions if output.ai_risk_level in ("Trung bình", "Cao") else []
    student_review = (output.nhan_xet_gui_sinh_vien or "").strip() or output.nhan_xet_chi_tiet

    return {
        "brain_used": brain_kind,
        "model_used": active_model,
        "diem_de_xuat": rounded,
        "rubric_breakdown": [item.model_dump() for item in output.rubric_breakdown],
        "common_errors": list(output.common_errors),
        "diem_manh": list(output.diem_manh),
        "diem_can_cai_thien": list(output.diem_can_cai_thien),
        "goi_y_sua_bai": list(output.goi_y_sua_bai),
        "nhan_xet_chi_tiet": output.nhan_xet_chi_tiet,
        "nhan_xet_gui_sinh_vien": student_review,
        "citation_checks": [item.model_dump() for item in output.citation_checks],
        "ai_risk_level": output.ai_risk_level,
        "ai_summary": ai_summary,
        "ai_flagged_passages": [item.model_dump() for item in output.ai_flagged_passages],
        "oral_questions": list(oral_q),
        "grounding_sources": sources,
    }


async def grade_with_nestor(
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission_text: str,
    layer1: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    sample_essays: list[dict[str, Any]],
    anomaly_info: dict[str, Any],
    force_strong: bool = False,
    strict_mode: bool = False,
) -> dict[str, Any]:
    brain_kind, model_name = await resolve_brain_for_task(
        settings=settings,
        assignment=assignment,
        anomaly_flag=bool(anomaly_info.get("anomaly_flag")),
        layer1_risk_score=int(layer1.get("layer1_risk_score", 0)),
        force_strong=force_strong,
    )
    try:
        return await _grade_on_brain(
            brain_kind=brain_kind,
            model_name=model_name,
            settings=settings,
            assignment=assignment,
            submission_text=submission_text,
            layer1=layer1,
            memory_rules=memory_rules,
            sample_essays=sample_essays,
            anomaly_info=anomaly_info,
            strict_mode=strict_mode,
        )
    except GeminiQuotaExhaustedError as g_err:
        mode = settings.get("brain_mode", "auto_online_first")
        if mode != "auto_online_first":
            raise

        reason_label = _gemini_reason_label(g_err.reason_kind)
        openai_key = (settings.get("openai_api_key") or "").strip()
        if openai_key and await check_internet_reachable():
            use_strong = (
                force_strong
                or (assignment.get("cap_hoc") == "cao_hoc" and settings.get("use_strong_for_cao_hoc", "true") == "true")
                or ((bool(anomaly_info.get("anomaly_flag")) or int(layer1.get("layer1_risk_score", 0)) >= 55) and settings.get("use_strong_for_high_risk", "true") == "true")
            )
            oa_model = (
                (settings.get("openai_strong_model") or settings.get("openai_model") or "gpt-4o").strip()
                if use_strong
                else (settings.get("openai_model") or "gpt-4o-mini").strip()
            )
            try:
                res = await _grade_on_brain(
                    brain_kind="openai_compat",
                    model_name=oa_model,
                    settings=settings,
                    assignment=assignment,
                    submission_text=submission_text,
                    layer1=layer1,
                    memory_rules=memory_rules,
                    sample_essays=sample_essays,
                    anomaly_info=anomaly_info,
                    strict_mode=strict_mode,
                )
                res["ai_summary"] = _prepend_summary_note(
                    res.get("ai_summary", ""),
                    f"{reason_label} → Nestor tự chuyển Cloud API ({oa_model})",
                )
                return res
            except CloudApiQuotaOrOverloadError:
                reason_label = f"{reason_label} & Cloud API ({oa_model}) quá tải"

        local_online, _ = await check_local_llm_health()
        if local_online:
            local_model = (settings.get("local_model_name") or "").strip() or get_active_local_model() or "local-gguf"
            res = await _grade_on_brain(
                brain_kind="local_gguf",
                model_name=local_model,
                settings=settings,
                assignment=assignment,
                submission_text=submission_text,
                layer1=layer1,
                memory_rules=memory_rules,
                sample_essays=sample_essays,
                anomaly_info=anomaly_info,
                strict_mode=strict_mode,
            )
            res["ai_summary"] = _prepend_summary_note(
                res.get("ai_summary", ""),
                f"{reason_label} → Nestor tự chuyển Não cục bộ ({local_model})",
            )
            return res

        raise
    except CloudApiQuotaOrOverloadError as c_err:
        if settings.get("brain_mode", "auto_online_first") != "auto_online_first":
            raise
        local_online, _ = await check_local_llm_health()
        if local_online:
            local_model = (settings.get("local_model_name") or "").strip() or get_active_local_model() or "local-gguf"
            res = await _grade_on_brain(
                brain_kind="local_gguf",
                model_name=local_model,
                settings=settings,
                assignment=assignment,
                submission_text=submission_text,
                layer1=layer1,
                memory_rules=memory_rules,
                sample_essays=sample_essays,
                anomaly_info=anomaly_info,
                strict_mode=strict_mode,
            )
            res["ai_summary"] = _prepend_summary_note(
                res.get("ai_summary", ""),
                f"Cloud API quá tải/hết hạn mức → Nestor tự chuyển Não cục bộ ({local_model})",
            )
            return res
        raise c_err


async def _run_chat_on_brain(
    brain_kind: str,
    model_name: str,
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission: dict[str, Any],
    chat_history: list[dict[str, Any]],
    user_message: str,
) -> tuple[str, str]:
    enable_web = settings.get("enable_web_grounding", "true") == "true"
    web_snippet = ""
    if brain_kind in ("openai_compat", "local_gguf") and enable_web:
        fc = await factcheck_literature_web(user_message, extra_query=user_message)
        if fc.get("context_text"):
            web_snippet = f"\nDữ liệu tra cứu Web:\n{fc['context_text']}\n"

    raw_text = submission.get("raw_text") or ""
    if brain_kind == "local_gguf":
        n_ctx = await _get_llama_context_size()
        essay_budget = min(14000, max(2400, int((n_ctx - 2000) * 2.1)))
    elif brain_kind == "gemini":
        essay_budget = 26000
    else:
        essay_budget = 16000

    sampled_essay = _sample_essay_across_sections(raw_text, essay_budget)
    system_ctx = f"""Bạn là Nestor — trợ lý AI chuyên ngành Văn học hỗ trợ giảng viên chấm và thẩm định bài tiểu luận.
Hãy trả lời ngắn gọn, sắc bén, thẳng vào trọng tâm câu hỏi của giảng viên bằng tiếng Việt học thuật tự nhiên.

Thông tin bài đang duyệt:
- Sinh viên: {submission.get('extracted_ho_ten')} (MSV: {submission.get('msv') or submission.get('extracted_msv')})
- Đề bài: {assignment.get('tieu_de')} — {assignment.get('de_bai')}
- Điểm hiện tại: {submission.get('diem_so')} / {assignment.get('thang_diem')} | Mức nghi vấn AI: {submission.get('ai_risk_level')}
- Cảnh báo nhảy vọt: {submission.get('anomaly_reason') or 'Không'}
- Tóm tắt Check AI: {submission.get('ai_summary')}
- Trích nội dung các phần của bài làm:
\"\"\"
{sampled_essay}
\"\"\"
{web_snippet}"""

    if brain_kind == "gemini":
        api_key = (settings.get("gemini_api_key") or "").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình Gemini API Key.")

        def _ask_gemini_model(target_model: str) -> tuple[str, str]:
            from google.genai import types

            client = _create_gemini_client(api_key, timeout_ms=45000)
            convo = "\n".join(
                f"{'Giảng viên' if m['role'] == 'user' else 'Nestor'}: {m['content']}"
                for m in chat_history[-6:]
            )
            full_prompt = f"{system_ctx}\n\nLịch sử trao đổi gần đây:\n{convo}\n\nGiảng viên hỏi: {user_message}\nNestor trả lời:"
            use_g_tools = _is_gemini_grounding_available_now(enable_web)
            cfg = types.GenerateContentConfig(
                temperature=0.3,
                tools=[types.Tool(google_search=types.GoogleSearch())] if use_g_tools else None,
            )
            cfg_plain = types.GenerateContentConfig(temperature=0.3)

            def _gen_chat(m_id: str) -> str:
                try:
                    resp = client.models.generate_content(model=m_id, contents=full_prompt, config=cfg)
                    return (getattr(resp, "text", "") or "").strip()
                except Exception as exc_chat:
                    if use_g_tools and _is_gemini_grounding_error(str(exc_chat)):
                        resp2 = client.models.generate_content(model=m_id, contents=full_prompt, config=cfg_plain)
                        _mark_gemini_grounding_unavailable()
                        return (getattr(resp2, "text", "") or "").strip()
                    raise

            try:
                return _gen_chat(target_model), target_model
            except Exception as exc:
                err_msg = str(exc)
                if not _is_gemini_model_not_found(err_msg):
                    raise
                for fb in _gemini_fallback_candidates(api_key, target_model, err_msg):
                    try:
                        return _gen_chat(fb), fb
                    except Exception as fb_exc:
                        if not _is_gemini_model_not_found(str(fb_exc)):
                            raise
                raise

        models_to_try = [model_name] + _gemini_quota_fallback_models(model_name)
        tried_models: list[str] = []
        saw_quota = False
        saw_overload = False
        last_exc: Exception | None = None
        for cand in models_to_try:
            try:
                reply, used_model = await asyncio.to_thread(_ask_gemini_model, cand)
                return reply, f"gemini:{used_model}"
            except Exception as exc:
                last_exc = exc
                err_s = str(exc)
                if _is_gemini_cascadable_error(err_s):
                    if _is_gemini_quota_error(err_s):
                        saw_quota = True
                    if _is_gemini_overload_error(err_s):
                        saw_overload = True
                    if cand not in tried_models:
                        tried_models.append(cand)
                    continue
                raise BrainExecutionError(f"Lỗi Gemini ({cand}): {exc}") from exc
        reason_kind = "mixed" if (saw_quota and saw_overload) else ("overload" if saw_overload else "quota")
        raise GeminiQuotaExhaustedError(model_name, tried_models, str(last_exc or ""), reason_kind=reason_kind)

    messages = [{"role": "system", "content": system_ctx}]
    for m in chat_history[-6:]:
        if m.get("role") in ("user", "assistant"):
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append({"role": "user", "content": user_message})

    if brain_kind == "openai_compat":
        api_key = (settings.get("openai_api_key") or "").strip()
        base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                base_url.rstrip("/") + "/chat/completions",
                json={"model": model_name, "messages": messages, "temperature": 0.3},
                headers=_build_openai_headers(base_url, api_key),
            )
            if resp.status_code in (429, 502, 503, 504):
                raise CloudApiQuotaOrOverloadError(f"Cloud API quá tải/hết hạn mức HTTP {resp.status_code}")
            if resp.status_code != 200:
                raise BrainExecutionError(f"Cloud API lỗi {resp.status_code}")
            return resp.json()["choices"][0]["message"]["content"].strip(), f"openai_compat:{model_name}"

    if await check_llama_server_health():
        convo_text = "\n".join(
            f"{'Giảng viên' if m['role'] == 'user' else 'Nestor'}: {m['content']}"
            for m in chat_history[-4:]
            if m.get("role") in ("user", "assistant")
        )
        local_user = (f"Trao đổi trước:\n{convo_text}\n\n" if convo_text else "") + f"Câu hỏi: {user_message}"
        async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
            reply = await _post_llama_with_context_retry(
                client=client,
                model_name=model_name,
                system_msg=system_ctx,
                user_prompt=local_user,
                max_tokens=700,
                temperature=0.3,
                json_mode=False,
            )
        return reply.strip(), f"local:{model_name}"
    if await check_ollama_health():
        async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
            resp = await client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={"model": model_name, "messages": messages, "stream": False},
            )
            if resp.status_code == 200:
                return resp.json()["message"]["content"].strip(), f"ollama:{model_name}"

    raise BrainExecutionError("Bộ não cục bộ chưa sẵn sàng để trả lời.")


async def chat_with_nestor_about_submission(
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission: dict[str, Any],
    chat_history: list[dict[str, Any]],
    user_message: str,
) -> tuple[str, str]:
    """Answer instructor's follow-up questions about the current essay using Nestor's active brain."""
    brain_kind, model_name = await resolve_brain_for_task(
        settings=settings,
        assignment=assignment,
        anomaly_flag=bool(submission.get("anomaly_flag")),
        layer1_risk_score=int((submission.get("layer1_metrics") or {}).get("layer1_risk_score", 0)),
        force_strong=False,
    )
    try:
        return await _run_chat_on_brain(
            brain_kind=brain_kind,
            model_name=model_name,
            settings=settings,
            assignment=assignment,
            submission=submission,
            chat_history=chat_history,
            user_message=user_message,
        )
    except (GeminiQuotaExhaustedError, CloudApiQuotaOrOverloadError) as exc:
        if settings.get("brain_mode", "auto_online_first") != "auto_online_first":
            raise
        if isinstance(exc, GeminiQuotaExhaustedError) and (settings.get("openai_api_key") or "").strip() and await check_internet_reachable():
            oa_model = (settings.get("openai_model") or "gpt-4o-mini").strip()
            try:
                return await _run_chat_on_brain("openai_compat", oa_model, settings, assignment, submission, chat_history, user_message)
            except CloudApiQuotaOrOverloadError:
                pass
        local_online, _ = await check_local_llm_health()
        if local_online:
            local_model = (settings.get("local_model_name") or "").strip() or get_active_local_model() or "local-gguf"
            return await _run_chat_on_brain("local_gguf", local_model, settings, assignment, submission, chat_history, user_message)
        raise


async def test_brain_connection(
    settings: dict[str, str],
    override_mode: str | None = None,
    override_gemini_key: str | None = None,
    override_gemini_model: str | None = None,
    override_openai_url: str | None = None,
    override_openai_key: str | None = None,
    override_openai_model: str | None = None,
) -> dict[str, Any]:
    target = override_mode or settings.get("brain_mode", "auto_online_first")
    if target == "auto_online_first":
        if (override_gemini_key or settings.get("gemini_api_key", "")).strip():
            target = "gemini"
        elif (override_openai_key or settings.get("openai_api_key", "")).strip():
            target = "openai_compat"
        else:
            target = "local_gguf"

    if target == "gemini":
        key = (override_gemini_key or settings.get("gemini_api_key", "")).strip()
        model = (override_gemini_model or settings.get("gemini_default_model", DEFAULT_GEMINI_MODEL)).strip()
        if not key:
            return {"ok": False, "message": "Chưa nhập Gemini API Key."}
        try:
            def _ping() -> tuple[str, str]:
                c = _create_gemini_client(key, timeout_ms=25000)
                try:
                    r = c.models.generate_content(model=model, contents="Trả lời đúng 1 câu: Nestor đã sẵn sàng.")
                    return (getattr(r, "text", "") or "").strip(), model
                except Exception as exc:
                    err_msg = str(exc)
                    if not _is_gemini_model_not_found(err_msg):
                        raise
                    for fb in _gemini_fallback_candidates(key, model, err_msg):
                        try:
                            r = c.models.generate_content(model=fb, contents="Trả lời đúng 1 câu: Nestor đã sẵn sàng.")
                            return (getattr(r, "text", "") or "").strip(), fb
                        except Exception:
                            continue
                    raise
            msg, actual = await asyncio.to_thread(_ping)
            note = f" (tự chuyển từ {model} sang {actual})" if actual != model else ""
            return {"ok": True, "model": actual, "message": f"Gemini ({actual}){note} kết nối thành công: {msg[:80]}"}
        except Exception as exc:
            err_s = str(exc)
            if _is_gemini_overload_error(err_s):
                return {"ok": False, "message": f"Máy chủ Gemini ({model}) đang quá tải (503). Hãy chọn gemini-3.5-flash-lite hoặc gemini-4-hydrogen, hoặc bật Tự động để fallback sang Não cục bộ."}
            if _is_gemini_quota_error(err_s):
                return {"ok": False, "message": f"Gemini ({model}) đang hết hạn mức API (429). Hãy chọn gemini-3.5-flash-lite / gemini-4-hydrogen hoặc đợi 1–2 phút."}
            return {"ok": False, "message": f"Lỗi kết nối Gemini ({model}): {exc}"}

    if target == "openai_compat":
        key = (override_openai_key or settings.get("openai_api_key", "")).strip()
        url = (override_openai_url or settings.get("openai_base_url", "https://api.openai.com/v1")).strip()
        model = (override_openai_model or settings.get("openai_model", "gpt-4o-mini")).strip()
        if not key:
            return {"ok": False, "message": "Chưa nhập Cloud API Key."}
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(
                    url.rstrip("/") + "/chat/completions",
                    json={"model": model, "messages": [{"role": "user", "content": "Reply OK"}], "max_tokens": 12},
                    headers=_build_openai_headers(url, key),
                )
                if r.status_code != 200:
                    return {"ok": False, "message": f"HTTP {r.status_code}: {r.text[:200]}"}
                return {"ok": True, "message": f"Cloud API ({model}) kết nối thành công!"}
        except Exception as exc:
            return {"ok": False, "message": f"Lỗi kết nối Cloud API: {exc}"}

    online, engine = await check_local_llm_health()
    if online:
        return {"ok": True, "message": f"Não cục bộ đang chạy ({engine}: {get_active_local_model() or 'ready'})."}
    return {
        "ok": False,
        "message": "Não cục bộ chưa chạy (llama-server/Ollama offline). Hãy tải model GGUF hoặc khởi chạy Nestor bằng Start-Nestor.bat.",
    }


async def _generate_feedback_on_brain(
    brain_kind: str,
    model_name: str,
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    tone: str,
) -> dict[str, Any]:
    enable_web = settings.get("enable_web_grounding", "true") == "true"
    tone_desc = {
        "hoc_thuat": "Chuẩn mực học thuật đại học/cao học, khách quan, tinh tế, chỉ rõ luận điểm và dẫn chứng văn học.",
        "khich_le": "Khích lệ, gợi mở tư duy phản biện, tôn trọng giọng điệu cá nhân của người viết và hướng dẫn sửa bài nhẹ nhàng.",
        "nghiem_khac": "Nghiêm khắc, chặt chẽ về lập luận, yêu cầu độ chính xác cao trong trích dẫn tác phẩm và lý luận phê bình.",
    }.get(tone, "Chuẩn mực học thuật và sư phạm.")

    rules_text = "\n".join(f"- {r['noi_dung']}" for r in memory_rules) or "- Đánh giá công tâm theo chuẩn ngành Văn học."
    score_info = f"{submission.get('diem_so')} / {assignment.get('thang_diem')}" if submission.get("diem_so") is not None else "Chưa chốt điểm"

    raw_text = submission.get("raw_text") or ""
    if brain_kind == "local_gguf":
        n_ctx = await _get_llama_context_size()
        essay_budget = min(18000, max(2600, int((n_ctx - 2400) * 2.1)))
    elif brain_kind == "gemini":
        essay_budget = 30000
    else:
        essay_budget = 20000

    sampled_text = _sample_essay_across_sections(raw_text, essay_budget)
    prior_notes = (submission.get("nhan_xet_chi_tiet") or "").strip()
    grading_context = f"\n- Tổng hợp nhận xét chuyên môn đã chấm trước đó: {prior_notes[:1800]}" if prior_notes else ""

    prompt = f"""Bạn là **Nestor** — trợ lý học thuật ngành Văn học hỗ trợ giảng viên viết nhận xét gửi trực tiếp cho sinh viên/học viên.

PHONG CÁCH NHẬN XÉT YÊU CẦU: {tone_desc}

QUY TẮC BẮT BUỘC:
1. Chỉ nhận xét dựa trên nội dung văn bản bài làm (bố cục, luận điểm, cảm thụ thẩm mỹ, diễn đạt, dẫn chứng văn học).
2. TUYỆT ĐỐI KHÔNG nhắc tới nghi vấn AI, Burstiness, hay từ ngữ kết tội trong phần nhận xét gửi sinh viên.
3. Bám sát Trí nhớ giảng viên:
{rules_text}

THÔNG TIN BÀI LÀM:
- Sinh viên: {submission.get('extracted_ho_ten') or 'Sinh viên'} (MSV: {submission.get('msv') or submission.get('extracted_msv') or '-'})
- Đề bài ({assignment.get('tieu_de', '')}): {assignment.get('de_bai', '')}
- Rubric: {assignment.get('yeu_cau_va_rubric', '')}
- Điểm hiện tại: {score_info}{grading_context}

NỘI DUNG BÀI LÀM (ĐÃ LẤY ĐỦ ĐẦU - GIỮA - CUỐI):
\"\"\"
{sampled_text}
\"\"\"

Hãy trả về JSON gồm:
- `diem_manh`: 2–4 điểm mạnh cụ thể của bài.
- `diem_can_cai_thien`: 2–4 hạn chế cần sửa.
- `goi_y_sua_bai`: 2–3 gợi ý sửa bài thực tế.
- `nhan_xet_gui_sinh_vien`: Đoạn nhận xét sư phạm hoàn chỉnh (4–6 câu mạch lạc, viết như giảng viên văn học trao đổi trực tiếp với sinh viên).
"""

    if brain_kind == "gemini":
        api_key = (settings.get("gemini_api_key") or "").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình Gemini API Key.")
        out, _, actual_model, _ = await _call_gemini_structured_with_cascade(
            api_key=api_key,
            model_name=model_name,
            prompt=prompt,
            enable_web_grounding=enable_web,
            schema_cls=NestorFeedbackOutput,
        )
        model_name = actual_model
    elif brain_kind == "openai_compat":
        api_key = (settings.get("openai_api_key") or "").strip()
        base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình API Key cho Cloud API.")
        raw = await _call_openai_raw_json(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            system_msg="Trả về DUY NHẤT JSON hợp lệ theo schema.",
            user_prompt=prompt,
            schema_cls=NestorFeedbackOutput,
            temperature=0.3,
        )
        out = NestorFeedbackOutput.model_validate(raw)
    else:
        raw = await _call_local_raw_json(
            model_name=model_name,
            system_msg="Bạn là Nestor. Trả về DUY NHẤT 1 đối tượng JSON hợp lệ theo mẫu.",
            user_prompt=prompt,
            json_template=LOCAL_FEEDBACK_JSON_TEMPLATE,
            max_tokens=1000,
            temperature=0.3,
        )
        out = NestorFeedbackOutput.model_validate(raw)

    return {
        "brain_used": f"{brain_kind}:{model_name}",
        "diem_manh": list(out.diem_manh),
        "diem_can_cai_thien": list(out.diem_can_cai_thien),
        "goi_y_sua_bai": list(out.goi_y_sua_bai),
        "nhan_xet_gui_sinh_vien": out.nhan_xet_gui_sinh_vien.strip(),
    }


async def generate_student_feedback(
    settings: dict[str, str],
    assignment: dict[str, Any],
    submission: dict[str, Any],
    memory_rules: list[dict[str, Any]],
    tone: str = "hoc_thuat",
) -> dict[str, Any]:
    """Generate polished literary feedback for a student essay across any active brain."""
    brain_kind, model_name = await resolve_brain_for_task(
        settings=settings,
        assignment=assignment,
        anomaly_flag=False,
        layer1_risk_score=0,
        force_strong=False,
    )
    try:
        return await _generate_feedback_on_brain(
            brain_kind=brain_kind,
            model_name=model_name,
            settings=settings,
            assignment=assignment,
            submission=submission,
            memory_rules=memory_rules,
            tone=tone,
        )
    except (GeminiQuotaExhaustedError, CloudApiQuotaOrOverloadError) as exc:
        if settings.get("brain_mode", "auto_online_first") != "auto_online_first":
            raise
        if isinstance(exc, GeminiQuotaExhaustedError) and (settings.get("openai_api_key") or "").strip() and await check_internet_reachable():
            oa_model = (settings.get("openai_model") or "gpt-4o-mini").strip()
            try:
                return await _generate_feedback_on_brain("openai_compat", oa_model, settings, assignment, submission, memory_rules, tone)
            except CloudApiQuotaOrOverloadError:
                pass
        local_online, _ = await check_local_llm_health()
        if local_online:
            local_model = (settings.get("local_model_name") or "").strip() or get_active_local_model() or "local-gguf"
            return await _generate_feedback_on_brain("local_gguf", local_model, settings, assignment, submission, memory_rules, tone)
        raise
