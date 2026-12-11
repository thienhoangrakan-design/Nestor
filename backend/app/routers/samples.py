from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from app.database import create_sample_essay, get_conn, list_sample_essays, update_sample_essay
from app.schemas import SampleEssayCreate, SampleEssayUpdate
from app.services.file_parser import FileParseError, parse_document_bytes

router = APIRouter(prefix="/api/samples", tags=["samples"])


@router.get("")
def list_samples_route(cap_hoc: Optional[str] = Query(default=None)) -> list[dict[str, Any]]:
    with get_conn() as conn:
        return list_sample_essays(conn, cap_hoc=cap_hoc)


@router.post("")
def create_sample_route(payload: SampleEssayCreate) -> dict[str, Any]:
    with get_conn() as conn:
        return create_sample_essay(conn, payload.model_dump())


@router.post("/upload")
async def upload_sample_file_route(
    tieu_de: str = Form(...),
    cap_hoc: str = Form("cu_nhan"),
    diem_so: float = Form(...),
    nhan_xet_cua_giang_vien: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    try:
        data = await file.read()
        parsed = parse_document_bytes(data, file.filename or "sample.docx")
    except FileParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with get_conn() as conn:
        return create_sample_essay(
            conn,
            {
                "tieu_de": tieu_de,
                "cap_hoc": cap_hoc,
                "diem_so": diem_so,
                "noi_dung": parsed.text,
                "nhan_xet_cua_giang_vien": nhan_xet_cua_giang_vien,
            },
        )


@router.put("/{sample_id}")
def update_sample_route(sample_id: int, payload: SampleEssayUpdate) -> dict[str, Any]:
    with get_conn() as conn:
        updated = update_sample_essay(conn, sample_id, payload.model_dump(exclude_none=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài mẫu.")
    return updated
