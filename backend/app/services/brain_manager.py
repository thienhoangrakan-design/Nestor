from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

from app.config import LLAMA_BASE_URL, LLAMA_SERVER_BIN, OLLAMA_BASE_URL
from app.schemas import NestorGradingOutput
from app.services.setup_downloader import get_active_local_model, get_installed_ggufs
from app.services.web_factcheck import check_internet_reachable, factcheck_literature_web


class BrainExecutionError(Exception):
    """Raised when the selected AI brain fails to produce a valid grading response."""


def round_score(value: float, step: float, max_scale: float) -> float:
    clamped = max(0.0, min(float(max_scale), float(value)))
    if step <= 0:
        return round(clamped, 2)
    rounded = round(clamped / step) * step
    return round(max(0.0, min(float(max_scale), rounded)), 4)


async def check_llama_server_health() -> bool:
    try:
        async with httpx.AsyncClient(timeout=0.6) as client:
            r = await client.get(f"{LLAMA_BASE_URL}/health")
            if r.status_code == 200:
                return True
            r2 = await client.get(f"{LLAMA_BASE_URL}/v1/models")
            return r2.status_code == 200
    except Exception:
        return False


async def check_ollama_health() -> bool:
    try:
        async with httpx.AsyncClient(timeout=0.6) as client:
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
        active_label = f"Gemini ({settings.get('gemini_default_model', 'gemini-2.5-flash')})"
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
            return (settings.get("gemini_strong_model") or "gemini-2.5-pro").strip()
        return (settings.get("gemini_default_model") or "gemini-2.5-flash").strip()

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
) -> str:
    cap_hoc_label = "Cao học (Thạc sĩ Văn học)" if assignment.get("cap_hoc") == "cao_hoc" else "Cử nhân Văn học"
    scale = float(assignment.get("thang_diem") or 10.0)
    rounding = float(assignment.get("buoc_lam_tron") or 0.25)

    rules_block = "\n".join(
        f"- [{r.get('nhom', 'chung')}] {r['noi_dung']}" for r in memory_rules
    ) or "- Chấm công tâm theo rubric học thuật ngành Văn học."

    if sample_essays:
        parts = []
        for idx, smp in enumerate(sample_essays[:4], start=1):
            parts.append(
                f"### Bài mẫu #{idx}: {smp['tieu_de']} (Cấp: {smp['cap_hoc']}, Điểm chuẩn: {smp['diem_so']})\n"
                f"Nhận xét GV: {smp.get('nhan_xet_cua_giang_vien', '')}\n"
                f"Trích bài mẫu:\n{smp['noi_dung'][:1600]}"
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
- `exact_quote` trong `ai_flagged_passages` PHẢI trích NGUYÊN VĂN CHÍNH XÁC chuỗi ký tự có trong bài làm (1–3 câu) để giao diện web bôi màu trực tiếp.
- `oral_questions`: CHỈ sinh 2–3 câu hỏi kiểm tra miệng ngắn khi `ai_risk_level` là `"Trung bình"` hoặc `"Cao"`; để `[]` nếu `"Thấp"`.

==================================================
7. TOÀN VĂN BÀI LÀM CẦN CHẤM
\"\"\"
{submission_text[:32000]}
\"\"\"
"""


def _extract_json_from_text(raw_text: str) -> dict[str, Any]:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def _normalize_output_dict(raw: dict[str, Any], default_scale: float) -> NestorGradingOutput:
    """Coerce slightly imperfect local-LLM JSON into strict NestorGradingOutput."""
    data = dict(raw)
    if "diem_de_xuat" not in data:
        data["diem_de_xuat"] = round(default_scale * 0.7, 2)
    if "nhan_xet_chi_tiet" not in data:
        data["nhan_xet_chi_tiet"] = "Đã hoàn tất đánh giá bài viết."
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
    if "ai_summary" not in data:
        data["ai_summary"] = f"Mức nghi vấn AI tổng thể: {risk}."
    return NestorGradingOutput.model_validate(data)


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


def _sync_call_gemini(
    api_key: str,
    model_name: str,
    prompt: str,
    enable_web_grounding: bool,
) -> tuple[NestorGradingOutput, list[dict[str, str]]]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    tools = [types.Tool(google_search=types.GoogleSearch())] if enable_web_grounding else None
    cfg: dict[str, Any] = {
        "temperature": 0.2,
        "response_mime_type": "application/json",
        "response_schema": NestorGradingOutput,
    }
    if tools:
        cfg["tools"] = tools

    try:
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(**cfg),
        )
    except Exception as exc:
        msg = str(exc)
        if tools and ("400" in msg or "INVALID_ARGUMENT" in msg or "schema" in msg.lower() or "mime_type" in msg.lower()):
            schema_json = json.dumps(NestorGradingOutput.model_json_schema(), ensure_ascii=False)
            fb_prompt = (
                prompt
                + "\n\nQUAN TRỌNG: Trả về DUY NHẤT 1 JSON hợp lệ tuân thủ schema sau:\n"
                + schema_json
            )
            response = client.models.generate_content(
                model=model_name,
                contents=fb_prompt,
                config=types.GenerateContentConfig(temperature=0.2, tools=tools),
            )
        else:
            raise

    sources = _extract_gemini_sources(response)
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, NestorGradingOutput):
        return parsed, sources
    if isinstance(parsed, dict):
        return NestorGradingOutput.model_validate(parsed), sources

    raw_text = getattr(response, "text", "") or ""
    if not raw_text:
        raise BrainExecutionError("Gemini trả về phản hồi rỗng.")
    return NestorGradingOutput.model_validate(_extract_json_from_text(raw_text)), sources


async def _call_openai_compat(
    base_url: str,
    api_key: str,
    model_name: str,
    prompt: str,
    scale: float,
) -> NestorGradingOutput:
    url = base_url.rstrip("/") + "/chat/completions"
    schema_hint = json.dumps(NestorGradingOutput.model_json_schema(), ensure_ascii=False)
    messages = [
        {
            "role": "system",
            "content": "Bạn là Nestor, trợ lý chấm bài Văn học. Trả về DUY NHẤT một đối tượng JSON hợp lệ theo đúng schema.",
        },
        {"role": "user", "content": prompt + "\n\nJSON Schema bắt buộc:\n" + schema_hint},
    ]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model_name,
        "messages": messages,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            raise BrainExecutionError(f"Cloud API trả lỗi {resp.status_code}: {resp.text[:300]}")
        content = resp.json()["choices"][0]["message"]["content"]
    return _normalize_output_dict(_extract_json_from_text(content), scale)


async def _call_local_llm(model_name: str, prompt: str, scale: float) -> NestorGradingOutput:
    schema_hint = json.dumps(NestorGradingOutput.model_json_schema(), ensure_ascii=False)
    messages = [
        {
            "role": "system",
            "content": "Bạn là Nestor, AI chấm bài Văn học tiếng Việt. Hãy trả về DUY NHẤT JSON hợp lệ theo schema được cung cấp, không giải thích ngoài JSON.",
        },
        {"role": "user", "content": prompt + "\n\nJSON Schema:\n" + schema_hint},
    ]

    if await check_llama_server_health():
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(
                f"{LLAMA_BASE_URL}/v1/chat/completions",
                json={
                    "model": model_name,
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": 1800,
                    "response_format": {"type": "json_object"},
                },
            )
            if resp.status_code != 200:
                raise BrainExecutionError(f"llama-server trả lỗi {resp.status_code}: {resp.text[:260]}")
            content = resp.json()["choices"][0]["message"]["content"]
        return _normalize_output_dict(_extract_json_from_text(content), scale)

    if await check_ollama_health():
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": model_name,
                    "messages": messages,
                    "format": "json",
                    "stream": False,
                    "options": {"temperature": 0.2, "num_predict": 1800},
                },
            )
            if resp.status_code != 200:
                raise BrainExecutionError(f"Ollama trả lỗi {resp.status_code}: {resp.text[:260]}")
            content = resp.json()["message"]["content"]
        return _normalize_output_dict(_extract_json_from_text(content), scale)

    raise BrainExecutionError(
        "Não cục bộ chưa chạy (llama-server/Ollama offline) và không có kết nối/API key Internet. "
        "Hãy nhập Gemini/OpenAI Key hoặc tải model GGUF trong mục 'Chọn Não'."
    )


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
    enable_web = settings.get("enable_web_grounding", "true") == "true"
    scale = float(assignment.get("thang_diem") or 10.0)
    step = float(assignment.get("buoc_lam_tron") or 0.25)

    web_context = ""
    sources: list[dict[str, str]] = []
    if brain_kind in ("openai_compat", "local_gguf") and enable_web:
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
    )

    if brain_kind == "gemini":
        api_key = (settings.get("gemini_api_key") or "").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình Gemini API Key.")
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                output, g_sources = await asyncio.to_thread(
                    _sync_call_gemini, api_key, model_name, prompt, enable_web
                )
                sources = g_sources
                break
            except Exception as exc:
                last_exc = exc
                err_s = str(exc)
                if any(k in err_s for k in ("429", "503", "500", "RESOURCE_EXHAUSTED", "UNAVAILABLE")) and attempt < 2:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                raise BrainExecutionError(f"Lỗi Gemini ({model_name}): {exc}") from exc
        else:
            raise BrainExecutionError(f"Lỗi Gemini ({model_name}): {last_exc}")
    elif brain_kind == "openai_compat":
        api_key = (settings.get("openai_api_key") or "").strip()
        base_url = (settings.get("openai_base_url") or "https://api.openai.com/v1").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình API Key cho Cloud API (OpenAI-Compatible).")
        output = await _call_openai_compat(base_url, api_key, model_name, prompt, scale)
    else:
        output = await _call_local_llm(model_name, prompt, scale)

    rounded = round_score(output.diem_de_xuat, step, scale)
    oral_q = output.oral_questions if output.ai_risk_level in ("Trung bình", "Cao") else []

    return {
        "brain_used": brain_kind,
        "model_used": model_name,
        "diem_de_xuat": rounded,
        "rubric_breakdown": [item.model_dump() for item in output.rubric_breakdown],
        "common_errors": list(output.common_errors),
        "nhan_xet_chi_tiet": output.nhan_xet_chi_tiet,
        "citation_checks": [item.model_dump() for item in output.citation_checks],
        "ai_risk_level": output.ai_risk_level,
        "ai_summary": output.ai_summary,
        "ai_flagged_passages": [item.model_dump() for item in output.ai_flagged_passages],
        "oral_questions": list(oral_q),
        "grounding_sources": sources,
    }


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
    enable_web = settings.get("enable_web_grounding", "true") == "true"

    web_snippet = ""
    if brain_kind in ("openai_compat", "local_gguf") and enable_web:
        fc = await factcheck_literature_web(user_message, extra_query=user_message)
        if fc.get("context_text"):
            web_snippet = f"\nDữ liệu tra cứu Web:\n{fc['context_text']}\n"

    system_ctx = f"""Bạn là Nestor — trợ lý AI chuyên ngành Văn học hỗ trợ giảng viên chấm và thẩm định bài tiểu luận.
Hãy trả lời ngắn gọn, sắc bén, thẳng vào trọng tâm câu hỏi của giảng viên bằng tiếng Việt học thuật tự nhiên.

Thông tin bài đang duyệt:
- Sinh viên: {submission.get('extracted_ho_ten')} (MSV: {submission.get('msv') or submission.get('extracted_msv')})
- Đề bài: {assignment.get('tieu_de')} — {assignment.get('de_bai')}
- Điểm hiện tại: {submission.get('diem_so')} / {assignment.get('thang_diem')} | Mức nghi vấn AI: {submission.get('ai_risk_level')}
- Cảnh báo nhảy vọt: {submission.get('anomaly_reason') or 'Không'}
- Tóm tắt Check AI: {submission.get('ai_summary')}
- Trích toàn văn bài làm (rút gọn):
\"\"\"
{(submission.get('raw_text') or '')[:10000]}
\"\"\"
{web_snippet}"""

    if brain_kind == "gemini":
        api_key = (settings.get("gemini_api_key") or "").strip()
        if not api_key:
            raise BrainExecutionError("Chưa cấu hình Gemini API Key.")

        def _ask_gemini() -> str:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            convo = "\n".join(
                f"{'Giảng viên' if m['role'] == 'user' else 'Nestor'}: {m['content']}"
                for m in chat_history[-6:]
            )
            full_prompt = f"{system_ctx}\n\nLịch sử trao đổi gần đây:\n{convo}\n\nGiảng viên hỏi: {user_message}\nNestor trả lời:"
            cfg = types.GenerateContentConfig(
                temperature=0.3,
                tools=[types.Tool(google_search=types.GoogleSearch())] if enable_web else None,
            )
            resp = client.models.generate_content(model=model_name, contents=full_prompt, config=cfg)
            return (getattr(resp, "text", "") or "").strip()

        reply = await asyncio.to_thread(_ask_gemini)
        return reply, f"{brain_kind}:{model_name}"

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
                headers={"Authorization": f"Bearer {api_key}"},
            )
            if resp.status_code != 200:
                raise BrainExecutionError(f"Cloud API lỗi {resp.status_code}")
            return resp.json()["choices"][0]["message"]["content"].strip(), f"{brain_kind}:{model_name}"

    # Local GGUF / Ollama
    if await check_llama_server_health():
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{LLAMA_BASE_URL}/v1/chat/completions",
                json={"model": model_name, "messages": messages, "temperature": 0.3, "max_tokens": 700},
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip(), f"local:{model_name}"
    if await check_ollama_health():
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={"model": model_name, "messages": messages, "stream": False},
            )
            if resp.status_code == 200:
                return resp.json()["message"]["content"].strip(), f"ollama:{model_name}"

    raise BrainExecutionError("Bộ não cục bộ chưa sẵn sàng để trả lời.")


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
        model = (override_gemini_model or settings.get("gemini_default_model", "gemini-2.5-flash")).strip()
        if not key:
            return {"ok": False, "message": "Chưa nhập Gemini API Key."}
        try:
            def _ping() -> str:
                from google import genai
                c = genai.Client(api_key=key)
                r = c.models.generate_content(model=model, contents="Trả lời đúng 1 câu: Nestor đã sẵn sàng.")
                return (getattr(r, "text", "") or "").strip()
            msg = await asyncio.to_thread(_ping)
            return {"ok": True, "message": f"Gemini ({model}) kết nối thành công: {msg[:80]}"}
        except Exception as exc:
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
                    headers={"Authorization": f"Bearer {key}"},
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
