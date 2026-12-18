from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.database import (
    add_submission_chat,
    delete_submission,
    get_assignment,
    get_conn,
    get_submission,
    list_memory_rules,
    list_submission_chats,
    load_settings,
    update_submission_fields,
    upsert_student,
)
from app.schemas import (
    GenerateFeedbackRequest,
    SubmissionChatRequest,
    SubmissionGradeRequest,
    SubmissionPatch,
)
from app.services.anomaly_detector import detect_longitudinal_anomaly
from app.services.batch_runner import grade_single_submission
from app.services.brain_manager import (
    BrainExecutionError,
    chat_with_nestor_about_submission,
    generate_student_feedback,
)

router = APIRouter(prefix="/api/submissions", tags=["submissions"])


@router.get("/{submission_id}")
def get_submission_route(submission_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        sub = get_submission(conn, submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bài làm.")
        anomaly = detect_longitudinal_anomaly(
            conn,
            msv=sub.get("msv") or sub.get("extracted_msv") or "",
            ho_ten=sub.get("extracted_ho_ten") or "",
            layer1=sub.get("layer1_metrics") or {},
            exclude_submission_id=submission_id,
        )
        chats = list_submission_chats(conn, submission_id)
    return {"submission": sub, "longitudinal_context": anomaly, "chats": chats}


@router.delete("/{submission_id}")
def delete_submission_route(submission_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        deleted = delete_submission(conn, submission_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài làm.")
    return {"ok": True, **deleted}


@router.patch("/{submission_id}")
def patch_submission_route(submission_id: int, payload: SubmissionPatch) -> dict[str, Any]:
    with get_conn() as conn:
        existing = get_submission(conn, submission_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bài làm.")

        updates: dict[str, Any] = {}
        new_ho_ten = payload.extracted_ho_ten if payload.extracted_ho_ten is not None else existing.get("extracted_ho_ten", "")
        new_msv = payload.extracted_msv if payload.extracted_msv is not None else (existing.get("msv") or existing.get("extracted_msv") or "")
        new_nganh = payload.extracted_chuyen_nganh if payload.extracted_chuyen_nganh is not None else existing.get("extracted_chuyen_nganh", "")
        new_dob = payload.extracted_dob if payload.extracted_dob is not None else existing.get("extracted_dob", "")

        if payload.extracted_ho_ten is not None:
            updates["extracted_ho_ten"] = payload.extracted_ho_ten.strip()
        if payload.extracted_msv is not None:
            clean_msv = payload.extracted_msv.strip().upper()
            updates["extracted_msv"] = clean_msv
            updates["msv"] = clean_msv or None
            new_msv = clean_msv
        if payload.extracted_chuyen_nganh is not None:
            updates["extracted_chuyen_nganh"] = payload.extracted_chuyen_nganh.strip()
        if payload.extracted_dob is not None:
            updates["extracted_dob"] = payload.extracted_dob.strip()

        if any(x is not None for x in (payload.extracted_ho_ten, payload.extracted_msv, payload.extracted_chuyen_nganh, payload.extracted_dob)):
            updates["metadata_missing"] = 0 if (new_ho_ten.strip() and new_msv.strip()) else 1

        if new_msv.strip():
            upsert_student(
                conn,
                msv=new_msv.strip(),
                ho_ten=new_ho_ten,
                chuyen_nganh=new_nganh,
                dob=new_dob,
                muc_do_chu_y=payload.student_muc_do_chu_y,
                ghi_chu_giang_vien=payload.student_ghi_chu_giang_vien,
            )

        if payload.diem_so is not None:
            updates["diem_so"] = float(payload.diem_so)
        if payload.marked is not None:
            updates["marked"] = 1 if payload.marked else 0
        if payload.marked_note is not None:
            updates["marked_note"] = payload.marked_note
        if payload.nhan_xet_chi_tiet is not None:
            updates["nhan_xet_chi_tiet"] = payload.nhan_xet_chi_tiet
        if payload.nhan_xet_gui_sinh_vien is not None:
            updates["nhan_xet_gui_sinh_vien"] = payload.nhan_xet_gui_sinh_vien
        if payload.diem_manh is not None:
            updates["diem_manh"] = payload.diem_manh
        if payload.diem_can_cai_thien is not None:
            updates["diem_can_cai_thien"] = payload.diem_can_cai_thien
        if payload.goi_y_sua_bai is not None:
            updates["goi_y_sua_bai"] = payload.goi_y_sua_bai
        if payload.ghi_chu_bai_lam is not None:
            updates["ghi_chu_bai_lam"] = payload.ghi_chu_bai_lam

        if payload.extracted_msv is not None or payload.extracted_ho_ten is not None:
            if existing.get("status") == "completed":
                anomaly = detect_longitudinal_anomaly(
                    conn,
                    msv=new_msv,
                    ho_ten=new_ho_ten,
                    layer1=existing.get("layer1_metrics") or {},
                    exclude_submission_id=submission_id,
                )
                updates["anomaly_flag"] = 1 if anomaly["anomaly_flag"] else 0
                updates["anomaly_reason"] = anomaly["anomaly_reason"]
                updates["strict_mode_used"] = 1 if anomaly["strict_mode"] else 0
            else:
                updates["anomaly_flag"] = 0
                updates["anomaly_reason"] = ""
                updates["strict_mode_used"] = 0

        updated = update_submission_fields(conn, submission_id, updates)
    return {"submission": updated}


@router.post("/{submission_id}/grade")
async def grade_submission_route(submission_id: int, payload: SubmissionGradeRequest | None = None) -> dict[str, Any]:
    body = payload or SubmissionGradeRequest()
    try:
        sub = await grade_single_submission(submission_id, force_strong=body.force_strong)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"submission": sub}


@router.post("/{submission_id}/chat")
async def chat_about_submission_route(submission_id: int, payload: SubmissionChatRequest) -> dict[str, Any]:
    msg = (payload.message or "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Nội dung câu hỏi không được để trống.")

    with get_conn() as conn:
        sub = get_submission(conn, submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bài làm.")
        assignment = get_assignment(conn, sub["assignment_id"])
        if assignment is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
        settings = load_settings(conn)
        history = list_submission_chats(conn, submission_id)
        add_submission_chat(conn, submission_id, "user", msg, brain_used="")

    try:
        reply, brain_tag = await chat_with_nestor_about_submission(
            settings=settings,
            assignment=assignment,
            submission=sub,
            chat_history=history,
            user_message=msg,
        )
    except BrainExecutionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    with get_conn() as conn:
        assistant_msg = add_submission_chat(conn, submission_id, "assistant", reply, brain_used=brain_tag)
        chats = list_submission_chats(conn, submission_id)

    return {"reply": assistant_msg, "chats": chats}


@router.post("/{submission_id}/generate-feedback")
async def generate_feedback_route(
    submission_id: int,
    payload: GenerateFeedbackRequest | None = None,
) -> dict[str, Any]:
    body = payload or GenerateFeedbackRequest()
    with get_conn() as conn:
        sub = get_submission(conn, submission_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bài làm.")
        assignment = get_assignment(conn, sub["assignment_id"])
        if assignment is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
        settings = load_settings(conn)
        memory_rules = list_memory_rules(conn, active_only=True)

    try:
        fb = await generate_student_feedback(
            settings=settings,
            assignment=assignment,
            submission=sub,
            memory_rules=memory_rules,
            tone=body.tone,
        )
    except BrainExecutionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    with get_conn() as conn:
        updated = update_submission_fields(
            conn,
            submission_id,
            {
                "diem_manh": fb["diem_manh"],
                "diem_can_cai_thien": fb["diem_can_cai_thien"],
                "goi_y_sua_bai": fb["goi_y_sua_bai"],
                "nhan_xet_gui_sinh_vien": fb["nhan_xet_gui_sinh_vien"],
                "nhan_xet_chi_tiet": sub.get("nhan_xet_chi_tiet") or fb["nhan_xet_gui_sinh_vien"],
            },
        )
    return {"submission": updated, "feedback": fb}
