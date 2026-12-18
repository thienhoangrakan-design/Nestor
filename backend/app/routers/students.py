from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.database import (
    bulk_assign_students_class,
    create_student_class,
    delete_student_class,
    get_conn,
    get_prior_submissions_for_student,
    get_student,
    get_student_classes_summary,
    list_students,
    resync_all_metadata,
    update_student_class,
    upsert_student,
)
from app.schemas import (
    BulkAssignClassRequest,
    StudentClassCreate,
    StudentClassUpdate,
    StudentCreateOrUpdate,
)

router = APIRouter(prefix="/api/students", tags=["students"])
classes_router = APIRouter(prefix="/api/classes", tags=["classes"])


@router.get("")
def list_students_route(
    q: str = Query(default=""),
    attention_only: bool = Query(default=False),
    lop_hoc: str = Query(default=""),
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return list_students(conn, search=q, attention_only=attention_only, lop_hoc=lop_hoc or None)


@router.post("/resync-metadata")
def resync_students_metadata_route() -> dict[str, Any]:
    with get_conn() as conn:
        res = resync_all_metadata(conn)
        students = list_students(conn)
        summary = get_student_classes_summary(conn)
    return {"ok": True, **res, "students": students, **summary}


@router.post("/bulk-assign-class")
def bulk_assign_class_route(payload: BulkAssignClassRequest) -> dict[str, Any]:
    with get_conn() as conn:
        updated = bulk_assign_students_class(conn, payload.msvs, payload.lop_hoc)
        summary = get_student_classes_summary(conn)
    return {"ok": True, "updated_count": updated, **summary}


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
            lop_hoc=payload.lop_hoc,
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
            lop_hoc=payload.lop_hoc,
        )
    return student or {}


@classes_router.get("")
def list_classes_route() -> dict[str, Any]:
    with get_conn() as conn:
        return get_student_classes_summary(conn)


@classes_router.post("")
def create_class_route(payload: StudentClassCreate) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            created = create_student_class(conn, payload.ten_lop, payload.mo_ta)
        return {"ok": True, "student_class": created}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@classes_router.put("/{class_id}")
def update_class_route(class_id: int, payload: StudentClassUpdate) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            updated = update_student_class(conn, class_id, ten_lop=payload.ten_lop, mo_ta=payload.mo_ta)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tập hồ sơ lớp.")
    return {"ok": True, "student_class": updated}


@classes_router.delete("/{class_id}")
def delete_class_route(class_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        deleted = delete_student_class(conn, class_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tập hồ sơ lớp.")
    return {"ok": True, **deleted}
