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
    set_db_path("file:test_nestor_shared?mode=memory&cache=shared")
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM nestor_chats")
        conn.execute("DELETE FROM submissions")
        conn.execute("DELETE FROM assignments")
        conn.execute("DELETE FROM sample_essays")
        conn.execute("DELETE FROM students")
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
        # Catalog & brain status
        cat = client.get("/api/brain/catalog")
        assert cat.status_code == 200 and len(cat.json()["catalog"]) == 5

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
