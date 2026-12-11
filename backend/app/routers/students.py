from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.database import (
    get_conn,
    get_prior_submissions_for_student,
    get_student,
    list_students,
    upsert_student,
)
from app.schemas import StudentCreateOrUpdate

router = APIRouter(prefix="/api/students", tags=["students"])


@router.get("")
def list_students_route(
    q: str = Query(default=""),
    attention_only: bool = Query(default=False),
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return list_students(conn, search=q, attention_only=attention_only)


@router.post("")
def create_student_route(payload: StudentCreateOrUpdate) -> dict[str, Any]:
    if not (payload.msv or "").strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập MSV.")
    with get_conn() as conn:
        student = upsert_student(
            conn,
            msv=payload.msv or "",
            ho_ten=payload.ho_ten or "",
            chuyen_nganh=payload.chuyen_nganh or "",
            dob=payload.dob or "",
            muc_do_chu_y=payload.muc_do_chu_y,
            ghi_chu_giang_vien=payload.ghi_chu_giang_vien,
        )
    return student or {}


@router.get("/{msv}")
def get_student_detail_route(msv: str) -> dict[str, Any]:
    with get_conn() as conn:
        student = get_student(conn, msv)
        if student is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy sinh viên.")
        submissions = get_prior_submissions_for_student(conn, msv=msv, ho_ten=student.get("ho_ten", ""))
        all_rows = conn.execute(
            """
            SELECT sub.*, a.tieu_de AS assignment_title, a.cap_hoc, a.thang_diem
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            WHERE sub.msv = ?
            ORDER BY sub.created_at DESC, sub.id DESC
            """,
            (msv,),
        ).fetchall()
        history = [dict(r) for r in all_rows]
    return {"student": student, "submissions": history, "completed_count": len(submissions)}


@router.put("/{msv}")
def update_student_route(msv: str, payload: StudentCreateOrUpdate) -> dict[str, Any]:
    with get_conn() as conn:
        if get_student(conn, msv) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy sinh viên.")
        student = upsert_student(
            conn,
            msv=msv,
            ho_ten=payload.ho_ten or "",
            chuyen_nganh=payload.chuyen_nganh or "",
            dob=payload.dob or "",
            muc_do_chu_y=payload.muc_do_chu_y,
            ghi_chu_giang_vien=payload.ghi_chu_giang_vien,
        )
    return student or {}
