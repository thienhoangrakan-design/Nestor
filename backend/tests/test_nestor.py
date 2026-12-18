from __future__ import annotations

import asyncio
import io
import json
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import openpyxl
import pytest
from fastapi.testclient import TestClient

NESTOR_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = NESTOR_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(NESTOR_ROOT) not in sys.path:
    sys.path.insert(0, str(NESTOR_ROOT))

from app.database import (  # noqa: E402
    create_assignment,
    create_submission,
    get_conn,
    init_db,
    list_memory_rules,
    set_db_path,
    update_submission_fields,
    upsert_student,
)
from app.main import app  # noqa: E402
from app.services.anomaly_detector import detect_longitudinal_anomaly  # noqa: E402
from app.services.brain_manager import (  # noqa: E402
    _extract_json_from_text,
    _normalize_output_dict,
    resolve_brain_for_task,
)
from app.services.file_parser import GoogleDocsAccessError, parse_docx_bytes  # noqa: E402
from app.services.layer1_analyzer import analyze_layer1  # noqa: E402
from app.services.metadata_extractor import extract_student_metadata  # noqa: E402
from app.services.web_factcheck import extract_literary_claims  # noqa: E402
from scripts.generate_samples import create_ai_suspect_docx, create_natural_student_docx  # noqa: E402

SAMPLE_NATURAL = NESTOR_ROOT / "sample_data" / "2156010042_NguyenMinhAnh_TruyenKieu.docx"
SAMPLE_AI = NESTOR_ROOT / "sample_data" / "2156010089_TranQuocBao_ChiPheo_AI_Suspect.docx"


@pytest.fixture(autouse=True)
def isolated_memory_db():
    import app.services.brain_manager as bm

    bm._GEMINI_GROUNDING_UNAVAILABLE_UNTIL = 0.0
    bm._GEMINI_FALLBACK_COOLDOWN_UNTIL.clear()
    set_db_path("file:test_nestor_shared?mode=memory&cache=shared")
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM nestor_chats")
        conn.execute("DELETE FROM submissions")
        conn.execute("DELETE FROM assignments")
        conn.execute("DELETE FROM sample_essays")
        conn.execute("DELETE FROM students")
        conn.execute("DELETE FROM student_classes")
    yield


def _ensure_samples_exist() -> None:
    if not SAMPLE_NATURAL.exists():
        create_natural_student_docx(SAMPLE_NATURAL)
    if not SAMPLE_AI.exists():
        create_ai_suspect_docx(SAMPLE_AI)


def test_docx_parsing_metadata_layer1_and_claim_extraction():
    _ensure_samples_exist()
    nat = parse_docx_bytes(SAMPLE_NATURAL.read_bytes())
    ai_doc = parse_docx_bytes(SAMPLE_AI.read_bytes())

    assert len(nat.font_anomalies) == 0
    assert len(ai_doc.font_anomalies) >= 1

    nat_meta = extract_student_metadata(nat.text, SAMPLE_NATURAL.name)
    ai_meta = extract_student_metadata(ai_doc.text, SAMPLE_AI.name)
    assert nat_meta["extracted_msv"] == "2156010042"
    assert ai_meta["extracted_msv"] == "2156010089"

    l1_nat = analyze_layer1(nat.text, nat.font_anomalies)
    l1_ai = analyze_layer1(ai_doc.text, ai_doc.font_anomalies)
    assert l1_ai["em_dash_count"] >= 3
    assert l1_ai["zero_width_count"] >= 2
    assert l1_ai["font_anomaly_count"] >= 1
    assert l1_ai["layer1_risk_score"] > l1_nat["layer1_risk_score"]
    assert l1_ai["burstiness_cv"] < l1_nat["burstiness_cv"]

    claims = extract_literary_claims(ai_doc.text)
    assert len(claims) >= 1


def test_longitudinal_anomaly_and_multi_brain_resolution():
    _ensure_samples_exist()
    ai_doc = parse_docx_bytes(SAMPLE_AI.read_bytes())
    l1_ai = analyze_layer1(ai_doc.text, ai_doc.font_anomalies)

    with get_conn() as conn:
        assert len(list_memory_rules(conn, active_only=True)) >= 3
        upsert_student(
            conn,
            msv="2156010089",
            ho_ten="Trần Quốc Bảo",
            muc_do_chu_y="can_theo_doi_ky",
            ghi_chu_giang_vien="Kỳ trước viết rời rạc.",
        )
        asg = create_assignment(conn, {"tieu_de": "Kỳ trước", "cap_hoc": "cu_nhan"})
        prev = create_submission(
            conn,
            {
                "assignment_id": asg["id"],
                "msv": "2156010089",
                "extracted_ho_ten": "Trần Quốc Bảo",
                "extracted_msv": "2156010089",
                "raw_text": "Bài viết cũ rời rạc.",
                "avg_sentence_len": 11.0,
                "burstiness_std": 9.5,
            },
        )
        update_submission_fields(conn, prev["id"], {"status": "completed", "diem_so": 5.0})

        anomaly = detect_longitudinal_anomaly(conn, msv="2156010089", ho_ten="Trần Quốc Bảo", layer1=l1_ai)
        assert anomaly["anomaly_flag"] is True

    # Online-first brain resolution tests
    async def _check_brains():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)):
            b1, m1 = await resolve_brain_for_task(
                {"brain_mode": "auto_online_first", "gemini_api_key": "k", "gemini_default_model": "gemini-2.5-flash", "gemini_strong_model": "gemini-2.5-pro", "use_strong_for_cao_hoc": "true"},
                {"cap_hoc": "cao_hoc"},
                anomaly_flag=False,
                layer1_risk_score=10,
            )
            assert b1 == "gemini" and m1 == "gemini-2.5-pro"

            b2, m2 = await resolve_brain_for_task(
                {"brain_mode": "auto_online_first", "gemini_api_key": "", "openai_api_key": "sk-test", "openai_model": "gpt-4o-mini"},
                {"cap_hoc": "cu_nhan"},
                anomaly_flag=False,
                layer1_risk_score=10,
            )
            assert b2 == "openai_compat" and m2 == "gpt-4o-mini"

        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=False)):
            b3, _ = await resolve_brain_for_task(
                {"brain_mode": "auto_online_first", "gemini_api_key": "k", "local_model_name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf"},
                {"cap_hoc": "cu_nhan"},
                anomaly_flag=False,
                layer1_risk_score=10,
            )
            assert b3 == "local_gguf"

    asyncio.run(_check_brains())

    # Local LLM markdown-fenced JSON parsing resilience
    raw_fenced = '```json\n{"diem_de_xuat": 7.5, "nhan_xet_chi_tiet": "Tốt", "ai_risk_level": "Medium"}\n```'
    norm = _normalize_output_dict(_extract_json_from_text(raw_fenced), 10.0)
    assert norm.diem_de_xuat == 7.5
    assert norm.ai_risk_level == "Trung bình"


def test_nestor_api_grading_chat_batch_and_excel():
    _ensure_samples_exist()

    async def fake_grade(**kwargs):
        if "Chí Phèo" in kwargs["submission_text"]:
            return {
                "brain_used": "gemini",
                "model_used": "gemini-2.5-pro",
                "diem_de_xuat": 6.5,
                "rubric_breakdown": [{"criterion": "Luận điểm", "max_score": 4.0, "score": 2.5, "comment": "Trơn tru nhưng thiếu chiều sâu."}],
                "common_errors": ["Lạm dụng cấu trúc cân đối AI", "Trích dẫn Hoài Thanh 1945 sai"],
                "nhan_xet_chi_tiet": "Cần kiểm chứng lại trích dẫn Hoài Thanh.",
                "citation_checks": [{"quote_or_claim": "Hoài Thanh 1945 về Chí Phèo", "status": "Nghi vấn bịa đặt", "explanation": "Thi nhân Việt Nam viết về Thơ mới."}],
                "ai_risk_level": "Cao",
                "ai_summary": "Nhiều dấu hiệu LLM.",
                "ai_flagged_passages": [
                    {
                        "exact_quote": "Trong nền văn học hiện thực phê phán Việt Nam giai đoạn 1930–1945, Nam Cao đóng vai trò như một cây bút xuất sắc với cái nhìn sâu sắc về số phận người nông dân.",
                        "risk_level": "Cao",
                        "category": "Cú pháp rập khuôn / Văn dịch",
                        "reason": "Cụm sáo mòn đặc trưng LLM.",
                    }
                ],
                "oral_questions": ["Em lấy trích dẫn Hoài Thanh 1945 từ sách nào?"],
                "grounding_sources": [{"title": "Thi nhân Việt Nam", "uri": "https://vi.wikipedia.org/wiki/Thi_nh%C3%A2n_Vi%E1%BB%87t_Nam"}],
            }
        return {
            "brain_used": "gemini",
            "model_used": "gemini-2.5-flash",
            "diem_de_xuat": 8.75,
            "rubric_breakdown": [],
            "common_errors": [],
            "nhan_xet_chi_tiet": "Bài viết có cảm thụ tốt.",
            "citation_checks": [],
            "ai_risk_level": "Thấp",
            "ai_summary": "Văn phong tự nhiên.",
            "ai_flagged_passages": [],
            "oral_questions": [],
            "grounding_sources": [],
        }

    with TestClient(app) as client:
        # Catalog & brain status (now includes Gemma 4 E4B, Gemma 4 12B, Qwen 3.8 27B)
        cat = client.get("/api/brain/catalog")
        assert cat.status_code == 200 and len(cat.json()["catalog"]) == 8
        cat_keys = {item["key"] for item in cat.json()["catalog"]}
        assert {"gemma-4-e4b", "gemma-4-12b", "qwen3.8-27b"}.issubset(cat_keys)

        asg_id = client.post("/api/assignments", json={"tieu_de": "Nestor Test", "cap_hoc": "cu_nhan"}).json()["id"]

        with open(SAMPLE_NATURAL, "rb") as f1, open(SAMPLE_AI, "rb") as f2:
            up = client.post(
                f"/api/assignments/{asg_id}/upload",
                files=[
                    ("files", (SAMPLE_NATURAL.name, f1.read(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
                    ("files", (SAMPLE_AI.name, f2.read(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
                ],
            )
        assert up.status_code == 200
        sub_nat_id = up.json()["results"][0]["submission"]["id"]
        sub_ai_id = up.json()["results"][1]["submission"]["id"]

        # Locked Google Doc test
        with patch("app.routers.assignments.fetch_google_doc_docx", side_effect=GoogleDocsAccessError("Bị khóa 403")):
            gd = client.post(f"/api/assignments/{asg_id}/import-gdocs", json={"urls": ["https://docs.google.com/document/d/abc/edit"]})
            assert gd.json()["results"][0]["ok"] is False

        # Batch grading with mocked Nestor brain
        with patch("app.services.batch_runner.grade_with_nestor", side_effect=fake_grade):
            client.post(f"/api/assignments/{asg_id}/batch/start", json={})
            for _ in range(30):
                st = client.get(f"/api/assignments/{asg_id}/batch/status").json()
                if not st["running"]:
                    break
                time.sleep(0.1)

        final_st = client.get(f"/api/assignments/{asg_id}/batch/status").json()
        assert final_st["completed"] == 2 and final_st["errors"] == 0

        # Interactive Nestor Q&A chat on the AI-suspect submission
        with patch("app.routers.submissions.chat_with_nestor_about_submission", new=AsyncMock(return_value=("Đoạn 3 có dấu hiệu bịa trích dẫn Hoài Thanh 1945.", "gemini:gemini-2.5-flash"))):
            chat_res = client.post(f"/api/submissions/{sub_ai_id}/chat", json={"message": "Đoạn 3 đáng ngờ ở điểm nào?"})
            assert chat_res.status_code == 200
            assert len(chat_res.json()["chats"]) == 2

        # Excel Export WITH and WITHOUT Marked
        exp1 = client.get(f"/api/assignments/{asg_id}/export?include_marked=true")
        wb1 = openpyxl.load_workbook(io.BytesIO(exp1.content))
        ws1 = wb1.active
        assert [ws1.cell(row=1, column=i).value for i in range(1, 8)] == [
            "Họ tên", "MSV", "Chuyên ngành", "DOB", "Điểm", "Marked", "Lưu ý / Nhận xét"
        ]
        assert ws1.freeze_panes == "A2"

        exp2 = client.get(f"/api/assignments/{asg_id}/export?include_marked=false")
        wb2 = openpyxl.load_workbook(io.BytesIO(exp2.content))
        ws2 = wb2.active
        assert [ws2.cell(row=1, column=i).value for i in range(1, 7)] == [
            "Họ tên", "MSV", "Chuyên ngành", "DOB", "Điểm", "Lưu ý / Nhận xét"
        ]
        assert ws2.max_column == 6

        # 1-click Demo Sample Loader endpoint
        asg2_id = client.post("/api/assignments", json={"tieu_de": "Demo Loader Test", "cap_hoc": "cu_nhan"}).json()["id"]
        demo_res = client.post(f"/api/assignments/{asg2_id}/load-demo-samples")
        assert demo_res.status_code == 200
        demo_items = demo_res.json()["results"]
        assert len(demo_items) == 2
        assert all(item["ok"] for item in demo_items)

        # Student feedback generation endpoint
        fake_fb = {
            "brain_used": "gemini:gemini-3.5-flash-lite",
            "diem_manh": ["Cảm thụ tinh tế hình tượng Thúy Kiều", "Lập luận sắc nét"],
            "diem_can_cai_thien": ["Cần mở rộng thêm liên hệ văn học trung đại"],
            "goi_y_sua_bai": ["Thêm một dẫn chứng từ Văn tế nghĩa sĩ Cần Giuộc"],
            "nhan_xet_gui_sinh_vien": "Bài viết thể hiện góc nhìn riêng sâu sắc và giọng văn truyền cảm.",
        }
        with patch("app.routers.submissions.generate_student_feedback", new=AsyncMock(return_value=fake_fb)):
            fb_res = client.post(f"/api/submissions/{sub_nat_id}/generate-feedback", json={"tone": "khich_le"})
            assert fb_res.status_code == 200
            fb_sub = fb_res.json()["submission"]
            assert fb_sub["nhan_xet_gui_sinh_vien"] == fake_fb["nhan_xet_gui_sinh_vien"]
            assert len(fb_sub["diem_manh"]) == 2


def test_deprecated_gemini_model_migration_and_404_fallback():
    from app.database import load_settings, save_settings
    from app.services.brain_manager import (
        _extract_suggested_gemini_model,
        _gemini_fallback_candidates,
        _is_gemini_model_not_found,
    )

    with get_conn() as conn:
        save_settings(conn, {"gemini_default_model": "gemini-2.5-flash", "gemini_strong_model": "gemini-2.5-pro"})

    # Re-running init_db must auto-migrate deprecated model IDs
    init_db()
    with get_conn() as conn:
        s = load_settings(conn)
    assert s["gemini_default_model"] == "gemini-3.5-flash-lite"
    assert s["gemini_strong_model"] == "gemini-3.5-flash"

    err_404 = "404 NOT_FOUND: This model models/gemini-2.5-flash is no longer available. Please update your code to use models/gemini-3.5-flash-lite"
    assert _is_gemini_model_not_found(err_404) is True
    assert _extract_suggested_gemini_model(err_404, "gemini-2.5-flash") == "gemini-3.5-flash-lite"

    with patch(
        "app.services.brain_manager.list_available_gemini_models",
        return_value=["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"],
    ):
        cands = _gemini_fallback_candidates("k", "gemini-2.5-flash", err_404)
        assert "gemini-4-hydrogen" in cands
        assert "gemini-4-neon" in cands
        assert "gemini-4-carbon" in cands

    with TestClient(app) as client:
        st = client.get("/api/settings").json()
        preset_ids = {p["id"] for p in st.get("gemini_presets", [])}
        assert {"gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon", "gemini-4-argon", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"}.issubset(preset_ids)


def test_local_context_trimming_and_auto_retry_on_400():
    import httpx
    from app.services.brain_manager import _call_local_llm, _smart_trim_essay_for_budget

    long_essay = ("Mở bài phân tích Truyện Kiều. " * 200) + ("Thân bài lập luận sâu sắc. " * 300) + ("Kết luận nhân đạo sâu xa. " * 200)
    trimmed = _smart_trim_essay_for_budget(long_essay, 3000)
    assert len(trimmed) < len(long_essay)
    assert "Mở bài phân tích Truyện Kiều" in trimmed
    assert "Kết luận nhân đạo sâu xa" in trimmed

    call_prompts: list[str] = []

    async def fake_post(self, url, json=None, **kwargs):
        call_prompts.append(json["messages"][1]["content"])
        if len(call_prompts) == 1:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "code": 400,
                        "message": "request (14019 tokens) exceeds the available context size (8192 tokens)",
                        "type": "exceed_context_size_error",
                        "n_prompt_tokens": 14019,
                        "n_ctx": 8192,
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"diem_de_xuat": 8.0, "nhan_xet_chi_tiet": "Tốt", "nhan_xet_gui_sinh_vien": "Bài viết khá.", "ai_risk_level": "Thấp"}'
                        }
                    }
                ]
            },
        )

    async def _run():
        with patch("app.services.brain_manager.check_llama_server_health", new=AsyncMock(return_value=True)), patch.object(
            httpx.AsyncClient, "post", new=fake_post
        ):
            out = await _call_local_llm("Qwen2.5-7B-Instruct-Q4_K_M.gguf", "7. TOÀN VĂN BÀI LÀM CẦN CHẤM\n\"\"\"\n" + long_essay + "\n\"\"\"", 10.0)
            return out

    out = asyncio.run(_run())
    assert len(call_prompts) == 2
    assert len(call_prompts[1]) < len(call_prompts[0])
    assert out.diem_de_xuat == 8.0
    assert out.nhan_xet_gui_sinh_vien == "Bài viết khá."


def test_long_essay_section_splitting_and_map_reduce_grading():
    from app.services.brain_manager import grade_with_nestor, split_essay_into_sections

    suspect_quote = (
        "Trong bối cảnh đổi mới phương pháp giảng dạy Ngữ văn hiện nay, hoạt động trải nghiệm không chỉ đóng vai trò như một cầu nối "
        "giữa lý thuyết và thực tiễn mà còn dệt nên những cung bậc cảm xúc sâu sắc cho người học."
    )
    thesis = (
        "MỞ ĐẦU\n"
        + ("Nghiên cứu tổ chức hoạt động trải nghiệm trong dạy học Ngữ văn ở trường phổ thông mang tính cấp thiết. " * 110)
        + "\n\nChương 1. Cơ sở lý luận về dạy học trải nghiệm\n"
        + ("Lý thuyết học tập trải nghiệm của David Kolb nhấn mạnh chu trình bốn bước gắn với cảm thụ tác phẩm văn chương. " * 130)
        + "\n\nChương 2. Thực trạng và thiết kế hoạt động trải nghiệm Ngữ văn\n"
        + ("Khảo sát tại các trường THPT cho thấy học sinh hứng thú khi nhập vai nhân vật Truyện Kiều và Chí Phèo. " * 80)
        + f"\n{suspect_quote}\n"
        + ("Thực nghiệm sư phạm chứng minh hiệu quả phát triển năng lực đọc hiểu văn bản tự sự. " * 80)
        + "\n\nKẾT LUẬN\n"
        + ("Tóm lại, mô hình tổ chức hoạt động trải nghiệm cần gắn chặt với đặc trưng thẩm mỹ của tác phẩm văn học. " * 110)
    )
    assert len(thesis) > 45000

    sections = split_essay_into_sections(thesis, max_chunk_chars=10000, max_sections=12)
    assert len(sections) >= 5
    joined_len = sum(len(s["text"]) for s in sections)
    assert joined_len >= len(thesis) * 0.96
    assert any("MỞ ĐẦU" in s["title"] or "Chương 1" in s["title"] for s in sections)

    map_calls = 0
    reduce_calls = 0

    async def fake_local_json(model_name, system_msg, user_prompt, json_template, **kwargs):
        nonlocal map_calls, reduce_calls
        if "BẠN ĐANG ĐỌC PHẦN" in user_prompt:
            map_calls += 1
            return {
                "section_summary": f"Tóm tắt phần #{map_calls}.",
                "strengths": ["Lập luận rõ ràng"],
                "weaknesses": [],
                "citations_mentioned": ["Truyện Kiều"],
                "style_notes": "Tự nhiên",
                "suspected_ai_quotes": [
                    {
                        "exact_quote": suspect_quote,
                        "risk_level": "Cao",
                        "category": "Cú pháp rập khuôn / Văn dịch",
                        "reason": "Cụm 'không chỉ... mà còn dệt nên' đặc trưng văn dịch AI.",
                    }
                ]
                if suspect_quote in user_prompt
                else [],
            }
        reduce_calls += 1
        assert "HỒ SƠ ĐỌC TOÀN VĂN" in user_prompt
        return {
            "diem_de_xuat": 8.25,
            "rubric_breakdown": [{"criterion": "Cơ sở lý luận & thực tiễn", "max_score": 10.0, "score": 8.25, "comment": "Đọc đủ toàn văn"}],
            "common_errors": [],
            "diem_manh": ["Bố cục chặt chẽ qua các chương"],
            "diem_can_cai_thien": ["Cần tự nhiên hơn ở phần diễn đạt lý luận"],
            "goi_y_sua_bai": ["Bổ sung bảng số liệu thực nghiệm cụ thể"],
            "nhan_xet_chi_tiet": "Tiểu luận hoàn chỉnh từ Mở đầu đến Kết luận.",
            "nhan_xet_gui_sinh_vien": "Bài tiểu luận có bố cục rõ ràng và bám sát mục tiêu Ngữ văn.",
            "citation_checks": [],
            "ai_risk_level": "Trung bình",
            "ai_summary": "Phát hiện 1 đoạn diễn đạt sáo mòn ở Chương 2.",
            "ai_flagged_passages": [],
            "oral_questions": ["Em đã khảo sát thực tế ở trường nào trong Chương 2?"],
        }

    async def _run():
        with patch("app.services.brain_manager._get_llama_context_size", new=AsyncMock(return_value=16384)), patch(
            "app.services.brain_manager.factcheck_literature_web",
            new=AsyncMock(return_value={"context_text": "", "sources": []}),
        ), patch("app.services.brain_manager._call_local_raw_json", new=fake_local_json):
            return await grade_with_nestor(
                settings={"brain_mode": "local_gguf", "local_model_name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf", "enable_web_grounding": "false"},
                assignment={"tieu_de": "Tiểu luận Ngữ văn", "cap_hoc": "cao_hoc", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text=thesis,
                layer1={"word_count": len(thesis.split()), "layer1_risk_score": 30},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    res = asyncio.run(_run())
    assert map_calls == len(sections)
    assert reduce_calls == 1
    assert "[Đã đọc toàn văn" in res["ai_summary"]
    assert any(p["exact_quote"] == suspect_quote for p in res["ai_flagged_passages"])


def test_gemini_429_cascade_and_auto_local_fallback():
    from app.schemas import NestorGradingOutput
    from app.services.brain_manager import BrainExecutionError, grade_with_nestor

    sample_out = NestorGradingOutput(
        diem_de_xuat=8.0,
        nhan_xet_chi_tiet="Đánh giá ổn định.",
        nhan_xet_gui_sinh_vien="Bài viết mạch lạc.",
        ai_risk_level="Thấp",
        ai_summary="Văn phong tự nhiên.",
    )

    # 1. gemini-3.5-flash returns 429 hard quota -> auto cascades to gemini-3.5-flash-lite
    called_models: list[str] = []

    def fake_sync_cascade(api_key, model_name, prompt, enable_web_grounding, schema_cls):
        called_models.append(model_name)
        if model_name == "gemini-3.5-flash":
            raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota, limit: 0, please check your plan and billing details.")
        return sample_out, [], model_name

    async def _case1():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)), patch(
            "app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_cascade
        ):
            return await grade_with_nestor(
                settings={
                    "brain_mode": "auto_online_first",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "gemini_strong_model": "gemini-3.5-flash",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T1", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài văn phân tích Truyện Kiều ngắn gọn nhưng giàu cảm xúc.",
                layer1={"word_count": 200, "layer1_risk_score": 10},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    res1 = asyncio.run(_case1())
    assert called_models[0] == "gemini-3.5-flash"
    assert res1["model_used"] == "gemini-3.5-flash-lite"
    assert "tự chuyển sang gemini-3.5-flash-lite" in res1["ai_summary"]

    # 2. All Gemini models 429 in auto_online_first -> falls back cleanly to Local GGUF
    def fake_sync_all_429(api_key, model_name, prompt, enable_web_grounding, schema_cls):
        raise RuntimeError("429 RESOURCE_EXHAUSTED: You exceeded your current quota, limit: 0")

    async def fake_local_ok(model_name, system_msg, user_prompt, json_template, **kwargs):
        return {
            "diem_de_xuat": 7.75,
            "nhan_xet_chi_tiet": "Chấm bằng Qwen cục bộ.",
            "nhan_xet_gui_sinh_vien": "Bài làm đạt yêu cầu cơ bản.",
            "ai_risk_level": "Thấp",
            "ai_summary": "Văn phong ổn.",
        }

    async def _case2():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)), patch(
            "app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_all_429
        ), patch("app.services.brain_manager.check_local_llm_health", new=AsyncMock(return_value=(True, "llama.cpp"))), patch(
            "app.services.brain_manager._get_llama_context_size", new=AsyncMock(return_value=16384)
        ), patch(
            "app.services.brain_manager._call_local_raw_json", side_effect=fake_local_ok
        ):
            return await grade_with_nestor(
                settings={
                    "brain_mode": "auto_online_first",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "local_model_name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T2", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài văn cảm nhận hình tượng người lính trong Tây Tiến.",
                layer1={"word_count": 200, "layer1_risk_score": 10},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    res2 = asyncio.run(_case2())
    assert res2["brain_used"] == "local_gguf"
    assert "tự chuyển Não cục bộ" in res2["ai_summary"]

    # 3. Forced gemini mode raises clean Vietnamese guidance error (no raw JSON dump)
    async def _case3():
        with patch("app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_all_429):
            await grade_with_nestor(
                settings={
                    "brain_mode": "gemini",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T3", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài văn thử nghiệm lỗi quota.",
                layer1={"word_count": 100, "layer1_risk_score": 5},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    with pytest.raises(BrainExecutionError) as exc_info:
        asyncio.run(_case3())
    msg = str(exc_info.value)
    assert "429 RESOURCE_EXHAUSTED" in msg
    assert "Chọn Não" in msg
    assert "aistudio.google.com/docs/rate-limits" not in msg


def test_gemini_503_overload_cascade_and_local_fallback():
    from app.schemas import NestorGradingOutput
    from app.services.brain_manager import BrainExecutionError, grade_with_nestor

    sample_out = NestorGradingOutput(
        diem_de_xuat=8.25,
        nhan_xet_chi_tiet="Đánh giá ổn.",
        nhan_xet_gui_sinh_vien="Bài viết tốt.",
        ai_risk_level="Thấp",
        ai_summary="Văn phong tự nhiên.",
    )

    # 1. gemini-3.5-flash returns 503 UNAVAILABLE (high demand) -> auto cascades to gemini-3.5-flash-lite
    called_models: list[str] = []

    def fake_sync_503_cascade(api_key, model_name, prompt, enable_web_grounding, schema_cls):
        called_models.append(model_name)
        if model_name == "gemini-3.5-flash":
            raise RuntimeError(
                "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}"
            )
        return sample_out, [], model_name

    async def _case1():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)), patch(
            "app.services.brain_manager.asyncio.sleep", new=AsyncMock(return_value=None)
        ), patch("app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_503_cascade):
            return await grade_with_nestor(
                settings={
                    "brain_mode": "auto_online_first",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "gemini_strong_model": "gemini-3.5-flash",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T503-1", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài văn cảm nhận Chí Phèo của Nam Cao.",
                layer1={"word_count": 180, "layer1_risk_score": 12},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    res1 = asyncio.run(_case1())
    assert called_models[0] == "gemini-3.5-flash"
    assert res1["model_used"] == "gemini-3.5-flash-lite"
    assert "quá tải (503)" in res1["ai_summary"]

    # 2. All Gemini models 503 in auto_online_first -> automatically falls back to Local GGUF
    def fake_sync_all_503(api_key, model_name, prompt, enable_web_grounding, schema_cls):
        raise RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")

    async def fake_local_ok(model_name, system_msg, user_prompt, json_template, **kwargs):
        return {
            "diem_de_xuat": 7.5,
            "nhan_xet_chi_tiet": "Đã chuyển sang Qwen2.5-7B cục bộ.",
            "nhan_xet_gui_sinh_vien": "Bài làm đạt chuẩn.",
            "ai_risk_level": "Thấp",
            "ai_summary": "Văn phong rõ ràng.",
        }

    async def _case2():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)), patch(
            "app.services.brain_manager.asyncio.sleep", new=AsyncMock(return_value=None)
        ), patch("app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_all_503), patch(
            "app.services.brain_manager.check_local_llm_health", new=AsyncMock(return_value=(True, "llama.cpp"))
        ), patch(
            "app.services.brain_manager._get_llama_context_size", new=AsyncMock(return_value=16384)
        ), patch(
            "app.services.brain_manager._call_local_raw_json", side_effect=fake_local_ok
        ):
            return await grade_with_nestor(
                settings={
                    "brain_mode": "auto_online_first",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "local_model_name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T503-2", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Tiểu luận dạy học Ngữ văn trải nghiệm.",
                layer1={"word_count": 200, "layer1_risk_score": 15},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    res2 = asyncio.run(_case2())
    assert res2["brain_used"] == "local_gguf"
    assert "tự chuyển Não cục bộ" in res2["ai_summary"]
    assert "503" in res2["ai_summary"]

    # 3. Forced gemini mode raises clean Vietnamese 503 guidance (no raw error dict)
    async def _case3():
        with patch("app.services.brain_manager.asyncio.sleep", new=AsyncMock(return_value=None)), patch(
            "app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_sync_all_503
        ):
            await grade_with_nestor(
                settings={
                    "brain_mode": "gemini",
                    "gemini_api_key": "k-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "T503-3", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài thử 503.",
                layer1={"word_count": 100, "layer1_risk_score": 5},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    with pytest.raises(BrainExecutionError) as exc_info:
        asyncio.run(_case3())
    msg = str(exc_info.value)
    assert "503 UNAVAILABLE" in msg
    assert "Chọn Não" in msg
    assert "This model is currently experiencing high demand" not in msg


def test_multiline_and_spaced_pdf_metadata_extraction():
    cover_multiline = """
ĐẠI HỌC QUỐC GIA HÀ NỘI
TRƯỜNG ĐẠI HỌC GIÁO DỤC

TIỂU LUẬN CUỐI KÌ
Sinh viên thực hiện
: Trịnh Khánh Huyền
MSV: 23010225
"""
    meta1 = extract_student_metadata(cover_multiline, "tieuluan.pdf")
    assert meta1["extracted_ho_ten"] == "Trịnh Khánh Huyền"
    assert meta1["extracted_msv"] == "23010225"

    cover_spaced = """
Giảng viên
:
PGS.TS. Lê Hải Anh
Họ tên: Tr ần Th ị Mai
MSV: 23010255
"""
    meta2 = extract_student_metadata(cover_spaced, "baocao.pdf")
    assert meta2["extracted_ho_ten"] == "Trần Thị Mai"
    assert meta2["extracted_msv"] == "23010255"


def test_comprehensive_filename_and_cover_metadata_extraction():
    cases = [
        ("23010244 - Trần Thị Ngọc Linh - Tiểu luận cuối kỳ.pdf", "Trần Thị Ngọc Linh", "23010244"),
        ("Tiểu luận cuối kì - Trịnh Khánh Huyền - 23010225.pdf", "Trịnh Khánh Huyền", "23010225"),
        ("Báo cáo cuối kì_Tran_Thi_Mai_23010255.docx", "Tran Thi Mai", "23010255"),
        ("QH2023S_NguyenMinhAnh_2156010042.pdf", "Nguyen Minh Anh", "2156010042"),
        ("Trần Văn An (23010299) - SP Ngữ văn.docx", "Trần Văn An", "23010299"),
    ]
    for fname, exp_name, exp_msv in cases:
        meta = extract_student_metadata("Bài tiểu luận phân tích tác phẩm văn học Việt Nam.", fname)
        assert meta["extracted_ho_ten"] == exp_name, f"Failed name for {fname}: got {meta}"
        assert meta["extracted_msv"] == exp_msv, f"Failed MSV for {fname}: got {meta}"

    # Verify advisor lines are ignored and combined student line + reextract endpoint work
    cover_only_advisor = """
TRƯỜNG ĐẠI HỌC GIÁO DỤC
Giảng viên hướng dẫn: PGS.TS. Lê Hải Anh
Sinh viên: Trịnh Khánh Huyền - 23010225
Lớp: QH2023S Sư phạm Ngữ văn
"""
    meta_cov = extract_student_metadata(cover_only_advisor, "tieuluan.pdf")
    assert meta_cov["extracted_ho_ten"] == "Trịnh Khánh Huyền"
    assert meta_cov["extracted_msv"] == "23010225"

    with TestClient(app) as client:
        asg_id = client.post("/api/assignments", json={"tieu_de": "Reextract Test", "cap_hoc": "cu_nhan"}).json()["id"]
        with get_conn() as conn:
            create_submission(
                conn,
                {
                    "assignment_id": asg_id,
                    "extracted_ho_ten": "",
                    "extracted_msv": "",
                    "source_type": "pdf",
                    "source_name": "23010244 - Trần Thị Ngọc Linh - Tiểu luận.pdf",
                    "raw_text": "Bài viết chưa rõ bìa nhưng có tên file rõ ràng.",
                    "metadata_missing": 1,
                },
            )
        r = client.post(f"/api/assignments/{asg_id}/reextract-metadata")
        assert r.status_code == 200
        body = r.json()
        assert body["updated_count"] == 1
        sub = body["submissions"][0]
        assert sub["extracted_ho_ten"] == "Trần Thị Ngọc Linh"
        assert sub["extracted_msv"] == "23010244"
        assert sub["metadata_missing"] == 0


def test_openai_compat_json_fallback_and_cloud_429_to_local_fallback():
    import httpx
    from app.services.brain_manager import _call_openai_raw_json, grade_with_nestor
    from app.schemas import NestorGradingOutput

    calls: list[dict] = []

    async def fake_oa_post(self, url, json=None, headers=None, **kwargs):
        calls.append({"url": str(url), "payload": dict(json or {}), "headers": dict(headers or {})})
        if len(calls) == 1:
            return httpx.Response(
                400,
                json={"error": {"message": "response_format type json_object is not supported on this free model"}},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"diem_de_xuat": 8.5, "nhan_xet_chi_tiet": "Tốt", "nhan_xet_gui_sinh_vien": "Bài viết sâu sắc.", "ai_risk_level": "Thấp"}'
                        }
                    }
                ]
            },
        )

    async def _case_rf():
        with patch.object(httpx.AsyncClient, "post", new=fake_oa_post):
            return await _call_openai_raw_json(
                base_url="https://openrouter.ai/api/v1",
                api_key="or-test",
                model_name="openrouter/free",
                system_msg="sys",
                user_prompt="usr",
                schema_cls=NestorGradingOutput,
            )

    raw_out = asyncio.run(_case_rf())
    assert raw_out["diem_de_xuat"] == 8.5
    assert "response_format" in calls[0]["payload"]
    assert "response_format" not in calls[1]["payload"]
    assert calls[0]["headers"].get("X-Title") == "Nestor LitGrader"

    # Case 2: Gemini 429 + OpenRouter 429 in auto_online_first -> cascades cleanly to Local GGUF
    def fake_gemini_429(api_key, model_name, prompt, enable_web_grounding, schema_cls):
        raise RuntimeError("429 RESOURCE_EXHAUSTED: You exceeded your current quota, limit: 0")

    async def fake_oa_429(self, url, json=None, headers=None, **kwargs):
        return httpx.Response(429, text="Rate limit exceeded on OpenRouter")

    async def fake_local_ok(model_name, system_msg, user_prompt, json_template, **kwargs):
        return {
            "diem_de_xuat": 8.0,
            "nhan_xet_chi_tiet": "Đã tự lùi về Qwen cục bộ.",
            "nhan_xet_gui_sinh_vien": "Bài viết đạt yêu cầu.",
            "ai_risk_level": "Thấp",
            "ai_summary": "Văn phong ổn.",
        }

    async def _case_chain():
        with patch("app.services.brain_manager.check_internet_reachable", new=AsyncMock(return_value=True)), patch(
            "app.services.brain_manager._sync_generate_structured_gemini", side_effect=fake_gemini_429
        ), patch.object(httpx.AsyncClient, "post", new=fake_oa_429), patch(
            "app.services.brain_manager.check_local_llm_health", new=AsyncMock(return_value=(True, "llama.cpp"))
        ), patch(
            "app.services.brain_manager._get_llama_context_size", new=AsyncMock(return_value=16384)
        ), patch(
            "app.services.brain_manager._call_local_raw_json", side_effect=fake_local_ok
        ):
            return await grade_with_nestor(
                settings={
                    "brain_mode": "auto_online_first",
                    "gemini_api_key": "g-test",
                    "gemini_default_model": "gemini-3.5-flash",
                    "openai_base_url": "https://openrouter.ai/api/v1",
                    "openai_api_key": "or-test",
                    "openai_model": "openrouter/free",
                    "local_model_name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
                    "enable_web_grounding": "false",
                },
                assignment={"tieu_de": "Chain", "cap_hoc": "cu_nhan", "thang_diem": 10.0, "buoc_lam_tron": 0.25},
                submission_text="Bài phân tích thơ mới Xuân Diệu.",
                layer1={"word_count": 220, "layer1_risk_score": 10},
                memory_rules=[],
                sample_essays=[],
                anomaly_info={"anomaly_flag": False},
            )

    chain_res = asyncio.run(_case_chain())
    assert chain_res["brain_used"] == "local_gguf"
    assert "Cloud API (openrouter/free) quá tải" in chain_res["ai_summary"]
    assert "tự chuyển Não cục bộ" in chain_res["ai_summary"]


def test_pdf_spaced_extension_font_family_and_2col_cover_metadata():
    import pymupdf
    from app.services.file_parser import _font_family_key, parse_document_bytes

    assert _font_family_key("TimesNewRomanPSMT") == _font_family_key("TimesNewRomanPS-BoldMT")
    assert _font_family_key("Times New Roman") == _font_family_key("Times New Roman,Italic")
    assert _font_family_key("ABCDEF+Calibri-Bold") == _font_family_key("Calibri")

    # Build a real in-memory PDF and pass it with a malformed ". pdf" filename
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Ho va ten: Nguyen Thi Hai Yen\nMSV: 23010317\nBai tieu luan Ngu van.")
    pdf_bytes = doc.tobytes()
    doc.close()

    parsed = parse_document_bytes(pdf_bytes, "23010317. Nguyễn Thị Hải Yến. pdf")
    assert parsed.detected_format == "pdf"
    assert "23010317" in parsed.text

    # 2-column cover layout where labels appear first, values appear below
    two_col_cover = """
ĐẠI HỌC QUỐC GIA HÀ NỘI
BÁO CÁO TIỂU LUẬN CUỐI KÌ
Lớp học phần:
Mã học phần:
Giảng viên hướng dẫn:
Khoá/Ngành đào tạo:
Họ và tên:
Mã sinh viên:
Tổ chức hoạt động trải nghiệm trong dạy học
Ngữ văn ở trường phổ thông.
TMT3012
PGS. TS. Lê Hải Anh.
QH2023S – Sư phạm Ngữ văn
Trần Trà My
23010258
"""
    m2 = extract_student_metadata(two_col_cover, "23010258. TRẦN TRÀ MY. TCHĐTN.pdf")
    assert m2["extracted_ho_ten"] == "Trần Trà My"
    assert m2["extracted_msv"] == "23010258"
    assert "Sư phạm Ngữ văn" in m2["extracted_chuyen_nganh"]

    # CamelCase broken PDF cover name + reextract fixing garbage cached name
    camel_cover = "Họ và tên: Đặng ThịHoa\nMã sinh viên: 23010210\nNgành: Sư phạm NgữVăn"
    m3 = extract_student_metadata(camel_cover, "23010210 Đặng Thị Hoa.pdf")
    assert m3["extracted_ho_ten"] == "Đặng Thị Hoa"
    assert m3["extracted_chuyen_nganh"] == "Sư phạm Ngữ văn"

    with TestClient(app) as client:
        asg_id = client.post("/api/assignments", json={"tieu_de": "Reextract Fix", "cap_hoc": "cu_nhan"}).json()["id"]
        with get_conn() as conn:
            create_submission(
                conn,
                {
                    "assignment_id": asg_id,
                    "extracted_ho_ten": "đ ã n én",
                    "extracted_msv": "",
                    "source_type": "pdf",
                    "source_name": "23010184. Nguyễn Phương Chi. HDTN-đã nén.pdf",
                    "raw_text": "Họ và tên sinh viên: Nguyễn Phương Chi\nMã sinh viên: 23010184",
                    "metadata_missing": 1,
                },
            )
        r = client.post(f"/api/assignments/{asg_id}/reextract-metadata")
        assert r.status_code == 200
        sub = r.json()["submissions"][0]
        assert sub["extracted_ho_ten"] == "Nguyễn Phương Chi"
        assert sub["extracted_msv"] == "23010184"
        assert sub["metadata_missing"] == 0


def test_gemini_grounding_429_retries_without_tools_and_local_reasoning_fallback():
    import httpx
    from types import SimpleNamespace
    import app.services.brain_manager as bm
    from app.schemas import NestorGradingOutput

    # 1. Gemini grounding 429 automatically retries without GoogleSearch tool and caches cooldown
    bm._GEMINI_GROUNDING_UNAVAILABLE_UNTIL = 0.0
    tool_flags: list[bool] = []

    class FakeModels:
        def generate_content(self, model, contents, config=None):
            has_tools = bool(getattr(config, "tools", None))
            tool_flags.append(has_tools)
            if has_tools:
                raise RuntimeError("429 RESOURCE_EXHAUSTED: You exceeded your current quota")
            return SimpleNamespace(
                text='{"diem_de_xuat": 8.75, "nhan_xet_chi_tiet": "Tốt", "nhan_xet_gui_sinh_vien": "Khá tốt.", "ai_risk_level": "Thấp", "ai_summary": "Tự nhiên."}',
                parsed=None,
                candidates=[],
            )

    class FakeClient:
        def __init__(self, api_key):
            self.models = FakeModels()

    with patch("google.genai.Client", FakeClient):
        out, src, used = bm._sync_generate_structured_gemini(
            api_key="k",
            model_name="gemini-3.5-flash-lite",
            prompt="Chấm bài văn",
            enable_web_grounding=True,
            schema_cls=NestorGradingOutput,
        )
    assert tool_flags == [True, False]
    assert out.diem_de_xuat == 8.75
    assert used == "gemini-3.5-flash-lite"
    assert bm._is_gemini_grounding_available_now(True) is False
    bm._GEMINI_GROUNDING_UNAVAILABLE_UNTIL = 0.0

    # 2. Local LLM reasoning_content fallback when content is empty (e.g. Gemma 4 thinking mode)
    async def fake_gemma_post(self, url, json=None, **kwargs):
        assert json.get("chat_template_kwargs") == {"enable_thinking": False}
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "reasoning_content": 'Suy luận xong:\n{"diem_de_xuat": 8.25, "nhan_xet_chi_tiet": "Sâu sắc", "nhan_xet_gui_sinh_vien": "Tốt.", "ai_risk_level": "Thấp", "ai_summary": "Ổn"}',
                        }
                    }
                ]
            },
        )

    async def _run_local():
        with patch("app.services.brain_manager.check_llama_server_health", new=AsyncMock(return_value=True)), patch.object(
            httpx.AsyncClient, "post", new=fake_gemma_post
        ):
            return await bm._call_local_llm("gemma-4-12b-it-Q4_K_M.gguf", "Prompt", 10.0)

    local_out = asyncio.run(_run_local())
    assert local_out.diem_de_xuat == 8.25

    # 3. Stale 'grading' status is recovered to 'pending' on init_db()
    with get_conn() as conn:
        asg = create_assignment(conn, {"tieu_de": "Recovery", "cap_hoc": "cu_nhan"})
        sub = create_submission(conn, {"assignment_id": asg["id"], "raw_text": "Bài văn", "status": "grading"})
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM submissions WHERE id = ?", (sub["id"],)).fetchone()
        assert row["status"] == "pending"


def test_delete_assignment_and_submission_cascades_cleanly():
    from app.database import add_submission_chat

    with TestClient(app) as client:
        asg1 = client.post("/api/assignments", json={"tieu_de": "Đợt 1", "cap_hoc": "cu_nhan"}).json()["id"]
        asg2 = client.post("/api/assignments", json={"tieu_de": "Đợt 2", "cap_hoc": "cu_nhan"}).json()["id"]

        with get_conn() as conn:
            s1_only = create_submission(
                conn,
                {
                    "assignment_id": asg1,
                    "msv": "23010991",
                    "extracted_ho_ten": "Nguyễn Văn Một",
                    "extracted_msv": "23010991",
                    "raw_text": "Bài văn của sinh viên chỉ thuộc đợt 1.",
                },
            )
            s1_shared = create_submission(
                conn,
                {
                    "assignment_id": asg1,
                    "msv": "23010992",
                    "extracted_ho_ten": "Trần Thị Hai",
                    "extracted_msv": "23010992",
                    "raw_text": "Bài văn của sinh viên có cả ở đợt 2.",
                },
            )
            s1_extra = create_submission(
                conn,
                {
                    "assignment_id": asg1,
                    "msv": "23010993",
                    "extracted_ho_ten": "Lê Văn Ba",
                    "extracted_msv": "23010993",
                    "raw_text": "Bài nộp riêng lẻ để test xóa 1 bài.",
                },
            )
            create_submission(
                conn,
                {
                    "assignment_id": asg2,
                    "msv": "23010992",
                    "extracted_ho_ten": "Trần Thị Hai",
                    "extracted_msv": "23010992",
                    "raw_text": "Bài đợt 2.",
                },
            )
            add_submission_chat(conn, s1_only["id"], "user", "Hỏi thử", "gemini")
            add_submission_chat(conn, s1_extra["id"], "user", "Hỏi bài 3", "gemini")

        # Delete a single submission (s1_extra) -> removes submission, chat, and orphan student 23010993
        del_sub = client.delete(f"/api/submissions/{s1_extra['id']}")
        assert del_sub.status_code == 200
        assert del_sub.json()["pruned_students"] == 1
        assert client.get(f"/api/submissions/{s1_extra['id']}").status_code == 404
        assert client.get("/api/students/23010993").status_code == 404

        # Delete assignment 1 -> deletes remaining submissions, chats, assignment, and orphan student 23010991
        # while keeping student 23010992 (who still has a submission in assignment 2)
        del_asg = client.delete(f"/api/assignments/{asg1}")
        assert del_asg.status_code == 200
        body = del_asg.json()
        assert body["deleted_submissions"] == 2
        assert body["pruned_students"] == 1
        assert client.get(f"/api/assignments/{asg1}").status_code == 404
        assert client.get(f"/api/students/23010991").status_code == 404
        assert client.get(f"/api/students/23010992").status_code == 200
        with get_conn() as conn:
            rem_chats = conn.execute(
                "SELECT COUNT(*) FROM nestor_chats WHERE submission_id IN (?, ?)",
                (s1_only["id"], s1_extra["id"]),
            ).fetchone()[0]
            assert rem_chats == 0


def test_resync_metadata_and_pdf_gap_and_nfc_normalization():
    import unicodedata
    import pymupdf
    from app.services.file_parser import parse_pdf_bytes

    # 1. Legacy broken names in submissions & students heal via /api/students/resync-metadata and init_db()
    with get_conn() as conn:
        asg_id = create_assignment(conn, {"tieu_de": "Heal Test", "cap_hoc": "cu_nhan"})["id"]
        broken_cases = [
            ("23010255", "Tr ần Th ị Mai", "23010255 - Trần Thị Mai.pdf", "Sinh viên: Trần Thị Mai\nMSV: 23010255"),
            ("23010216", "LÊ THỊ HƯ ƠNG", "23010216 - LÊ THỊ HƯƠNG.pdf", "Bài tiểu luận."),
            ("23010222", "Lê Kh ánh Huy ền", "23010222 - Lê Khánh Huyền.pdf", "Sinh viên thực hiện: Lê Khánh Huyền"),
            ("23010263", "Vũ Mai Ng ân", "23010263- Vũ Mai Ngân .pdf", "Bài tiểu luận."),
            ("23010205", "Vi Th úy Hảo.tchdtn", "23010205-Vi Thúy Hảo.tchdtn-đã nén.pdf", "Sinh viên thực hiện: Vi Thúy Hảo"),
            ("23010206", "", "23010206. Nguyễn Đức Hậu.pdf", "Bài làm không có bìa."),
            ("23010184", "đ ã n én", "23010184. Nguyễn Phương Chi. HDTN-đã nén.pdf", "Bài làm."),
        ]
        for msv, bad_name, fname, text in broken_cases:
            create_submission(
                conn,
                {
                    "assignment_id": asg_id,
                    "msv": msv,
                    "extracted_ho_ten": bad_name,
                    "extracted_msv": msv,
                    "source_type": "pdf",
                    "source_name": fname,
                    "raw_text": text,
                    "metadata_missing": 1 if not bad_name else 0,
                },
            )
            conn.execute("UPDATE students SET ho_ten = ? WHERE msv = ?", (bad_name, msv))

    with TestClient(app) as client:
        r = client.post("/api/students/resync-metadata")
        assert r.status_code == 200
        students_map = {s["msv"]: s["ho_ten"] for s in r.json()["students"]}
        assert students_map == {
            "23010255": "Trần Thị Mai",
            "23010216": "Lê Thị Hương",
            "23010222": "Lê Khánh Huyền",
            "23010263": "Vũ Mai Ngân",
            "23010205": "Vi Thúy Hảo",
            "23010206": "Nguyễn Đức Hậu",
            "23010184": "Nguyễn Phương Chi",
        }
        subs = client.get(f"/api/assignments/{asg_id}").json()["submissions"]
        assert all(s["metadata_missing"] == 0 for s in subs)

    # 2. PDF gap-aware extraction + NFC normalization + PUA stripping
    doc = pymupdf.open()
    page = doc.new_page()
    # Insert NFD Vietnamese via insert_htmlbox (supports full Unicode) and separated word spans via insert_text
    nfd_text = unicodedata.normalize("NFD", "Họ và tên: Nguyễn Đức Hậu")
    page.insert_htmlbox((72, 72, 500, 140), nfd_text)
    page.insert_text((72, 165), "to", fontsize=12)
    page.insert_text((85.5, 165), "long", fontsize=12)
    pdf_bytes = doc.tobytes()
    doc.close()

    parsed = parse_pdf_bytes(pdf_bytes)
    assert parsed.text == unicodedata.normalize("NFC", parsed.text)
    assert "Nguyễn Đức Hậu" in parsed.text
    assert "to long" in parsed.text


def test_pending_uploads_do_not_trigger_anomaly_and_nocache_headers():
    _ensure_samples_exist()

    with TestClient(app) as client:
        # 1. Verify no-store Cache-Control headers on / and /static/app.js
        r_idx = client.get("/")
        assert r_idx.status_code == 200
        assert "no-store" in (r_idx.headers.get("cache-control") or "").lower()
        r_js = client.get("/static/app.js")
        assert r_js.status_code == 200
        assert "no-store" in (r_js.headers.get("cache-control") or "").lower()

        # 2. Seed a prior completed + marked submission for student 2156010089
        asg1 = client.post("/api/assignments", json={"tieu_de": "Đợt cũ", "cap_hoc": "cu_nhan"}).json()["id"]
        with get_conn() as conn:
            prev = create_submission(
                conn,
                {
                    "assignment_id": asg1,
                    "msv": "2156010089",
                    "extracted_ho_ten": "Trần Quốc Bảo",
                    "extracted_msv": "2156010089",
                    "raw_text": "Bài văn kỳ trước ngắn gọn.",
                    "status": "completed",
                    "marked": 1,
                },
            )
            update_submission_fields(conn, prev["id"], {"status": "completed", "diem_so": 5.0, "marked": 1})

        # 3. Upload SAMPLE_AI (same MSV 2156010089) to a new assignment -> pending must NOT have anomaly_flag=1
        asg2 = client.post("/api/assignments", json={"tieu_de": "Đợt mới", "cap_hoc": "cu_nhan"}).json()["id"]
        with open(SAMPLE_AI, "rb") as f:
            up = client.post(
                f"/api/assignments/{asg2}/upload",
                files=[("files", (SAMPLE_AI.name, f.read(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
            )
        assert up.status_code == 200
        sub_pending = up.json()["results"][0]["submission"]
        assert sub_pending["status"] == "pending"
        assert sub_pending["anomaly_flag"] == 0
        assert sub_pending["anomaly_reason"] == ""

        # 4. Stale pending anomaly_flag in DB is auto-cleared on init_db()
        with get_conn() as conn:
            conn.execute("UPDATE submissions SET anomaly_flag = 1, anomaly_reason = 'Stale' WHERE id = ?", (sub_pending["id"],))
        init_db()
        sub_after = client.get(f"/api/submissions/{sub_pending['id']}").json()["submission"]
        assert sub_after["anomaly_flag"] == 0
        assert sub_after["anomaly_reason"] == ""


def test_delete_all_assignments_wipes_everything():
    from app.database import add_submission_chat

    with TestClient(app) as client:
        a1 = client.post("/api/assignments", json={"tieu_de": "A1", "cap_hoc": "cu_nhan", "lop_hoc": "QH2023S"}).json()["id"]
        a2 = client.post("/api/assignments", json={"tieu_de": "A2", "cap_hoc": "cu_nhan"}).json()["id"]
        with get_conn() as conn:
            s1 = create_submission(conn, {"assignment_id": a1, "msv": "23010001", "extracted_ho_ten": "Sinh Viên A", "extracted_msv": "23010001", "raw_text": "Text 1"})
            create_submission(conn, {"assignment_id": a2, "msv": "23010002", "extracted_ho_ten": "Sinh Viên B", "extracted_msv": "23010002", "extracted_chuyen_nganh": "QH.2023.S - Ngữ văn", "raw_text": "Text 2"})
            add_submission_chat(conn, s1["id"], "user", "Hỏi", "gemini")

        res = client.delete("/api/assignments")
        assert res.status_code == 200
        body = res.json()
        assert body["deleted_assignments"] == 2
        assert body["deleted_submissions"] == 2
        assert body["pruned_students"] == 2

        assert client.get("/api/assignments").json() == []
        assert client.get("/api/students").json() == []
        with get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM nestor_chats").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM students").fetchone()[0] == 0


def test_class_portfolios_normalization_filtering_and_bulk_assign():
    from app.services.metadata_extractor import normalize_class_name

    # Verify variant collapsing
    for variant in (
        "QH2023S – Sư phạm Ngữ văn",
        "QH.2023.S – Sư phạm Ngữ văn",
        "QH-2023-S; Sư phạm Ngữ văn",
        "QH 2023 S – Sư phạm Ngữ văn",
        "QH23S – Sư phạm Ngữ văn",
    ):
        assert normalize_class_name(variant) == "QH2023S"
    assert normalize_class_name("QH2021S – SƯ PHẠM LỊCH SỬ ĐỊA LÝ") == "QH2021S"
    assert normalize_class_name("Sư Phạm Ngữ Văn") == "Sư phạm Ngữ văn"

    with TestClient(app) as client:
        asg_id = client.post("/api/assignments", json={"tieu_de": "Lớp Test", "cap_hoc": "cu_nhan"}).json()["id"]
        with get_conn() as conn:
            create_submission(conn, {"assignment_id": asg_id, "msv": "23010101", "extracted_ho_ten": "Nguyễn Văn A", "extracted_msv": "23010101", "extracted_chuyen_nganh": "QH.2023.S – Sư phạm Ngữ văn", "raw_text": "Bài 1"})
            create_submission(conn, {"assignment_id": asg_id, "msv": "23010102", "extracted_ho_ten": "Trần Thị B", "extracted_msv": "23010102", "extracted_chuyen_nganh": "QH-2023-S Sư phạm Ngữ văn", "raw_text": "Bài 2"})
            create_submission(conn, {"assignment_id": asg_id, "msv": "23010103", "extracted_ho_ten": "Lê Văn C", "extracted_msv": "23010103", "extracted_chuyen_nganh": "", "raw_text": "Bài 3"})

        cls_summary = client.get("/api/classes").json()
        assert cls_summary["total_students"] == 3
        assert cls_summary["unassigned_count"] == 1
        cls_names = {c["ten_lop"]: c["student_count"] for c in cls_summary["classes"]}
        assert cls_names["QH2023S"] == 2

        # Filter students by class and unassigned
        qh_students = client.get("/api/students?lop_hoc=QH2023S").json()
        assert {s["msv"] for s in qh_students} == {"23010101", "23010102"}
        un_students = client.get("/api/students?lop_hoc=__unassigned__").json()
        assert [s["msv"] for s in un_students] == ["23010103"]

        # Create a custom class portfolio & bulk-assign student 23010103 to it
        c_new = client.post("/api/classes", json={"ten_lop": "Lớp K68 Văn Chất lượng cao", "mo_ta": "Nhóm CLC"}).json()["student_class"]
        bulk = client.post("/api/students/bulk-assign-class", json={"msvs": ["23010103"], "lop_hoc": "Lớp K68 Văn Chất lượng cao"}).json()
        assert bulk["updated_count"] == 1
        assert bulk["unassigned_count"] == 0

        # Rename class updates students too
        upd = client.put(f"/api/classes/{c_new['id']}", json={"ten_lop": "K68-CLC"}).json()
        assert upd["student_class"]["ten_lop"] == "K68-CLC"
        st_c = client.get("/api/students/23010103").json()["student"]
        assert st_c["lop_hoc"] == "K68-CLC"

        # Delete class moves students back to unassigned without deleting submissions
        del_cls = client.delete(f"/api/classes/{c_new['id']}").json()
        assert del_cls["ok"] is True
        assert client.get("/api/students?lop_hoc=__unassigned__").json()[0]["msv"] == "23010103"
