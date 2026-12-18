from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.config import PROJECT_ROOT
from app.database import (
    create_assignment,
    create_submission,
    delete_all_assignments,
    delete_assignment,
    get_assignment,
    get_conn,
    list_assignments,
    list_submissions_for_assignment,
    resync_all_metadata,
    update_assignment,
)
from app.schemas import (
    AssignmentCreate,
    AssignmentUpdate,
    BatchStartRequest,
    GoogleDocsImportRequest,
)
from app.services.batch_runner import batch_manager
from app.services.excel_exporter import export_assignment_excel
from app.services.file_parser import (
    FileParseError,
    GoogleDocsAccessError,
    fetch_google_doc_docx,
    parse_document_bytes,
    parse_docx_bytes,
)
from app.services.layer1_analyzer import analyze_layer1
from app.services.metadata_extractor import extract_student_metadata

router = APIRouter(prefix="/api/assignments", tags=["assignments"])


def _ingest_parsed_submission(
    assignment_id: int,
    filename: str,
    source_type: str,
    parsed_text: str,
    font_anomalies: list[dict[str, Any]],
) -> dict[str, Any]:
    meta = extract_student_metadata(parsed_text, filename)
    layer1 = analyze_layer1(parsed_text, font_anomalies=font_anomalies)
    with get_conn() as conn:
        sub = create_submission(
            conn,
            {
                "assignment_id": assignment_id,
                "msv": meta["extracted_msv"] or None,
                "extracted_ho_ten": meta["extracted_ho_ten"],
                "extracted_msv": meta["extracted_msv"],
                "extracted_chuyen_nganh": meta["extracted_chuyen_nganh"],
                "extracted_dob": meta["extracted_dob"],
                "metadata_missing": meta["metadata_missing"],
                "source_type": source_type,
                "source_name": filename,
                "raw_text": parsed_text,
                "status": "pending",
                "word_count": layer1["word_count"],
                "sentence_count": layer1["sentence_count"],
                "avg_sentence_len": layer1["avg_sentence_len"],
                "burstiness_std": layer1["burstiness_std"],
                "punctuation_ratio": layer1["punctuation_ratio"],
                "layer1_metrics": layer1,
                "anomaly_flag": 0,
                "anomaly_reason": "",
                "strict_mode_used": 0,
            },
        )
    return sub


@router.get("")
def list_assignments_route() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return list_assignments(conn)


@router.post("")
def create_assignment_route(payload: AssignmentCreate) -> dict[str, Any]:
    with get_conn() as conn:
        return create_assignment(conn, payload.model_dump())


@router.delete("")
def delete_all_assignments_route() -> dict[str, Any]:
    batch_manager.cancel_all()
    with get_conn() as conn:
        deleted = delete_all_assignments(conn)
    return {"ok": True, **deleted}


@router.get("/{assignment_id}")
def get_assignment_route(assignment_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        assignment = get_assignment(conn, assignment_id)
        if assignment is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
        submissions = list_submissions_for_assignment(conn, assignment_id)
    return {"assignment": assignment, "submissions": submissions}


@router.put("/{assignment_id}")
def update_assignment_route(assignment_id: int, payload: AssignmentUpdate) -> dict[str, Any]:
    with get_conn() as conn:
        updated = update_assignment(conn, assignment_id, payload.model_dump(exclude_none=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
    return updated


@router.delete("/{assignment_id}")
def delete_assignment_route(assignment_id: int) -> dict[str, Any]:
    batch_manager.cancel(assignment_id)
    with get_conn() as conn:
        deleted = delete_assignment(conn, assignment_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
    return {"ok": True, **deleted}


@router.post("/{assignment_id}/upload")
async def upload_submissions_route(
    assignment_id: int,
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    with get_conn() as conn:
        if get_assignment(conn, assignment_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")

    results: list[dict[str, Any]] = []
    for f in files:
        fname = f.filename or "untitled"
        try:
            data = await f.read()
            parsed = parse_document_bytes(data, fname)
            source_type = parsed.detected_format or ("pdf" if re.sub(r"\s+", "", fname.lower()).endswith(".pdf") else "docx")
            sub = _ingest_parsed_submission(
                assignment_id=assignment_id,
                filename=fname,
                source_type=source_type,
                parsed_text=parsed.text,
                font_anomalies=parsed.font_anomalies,
            )
            results.append({"filename": fname, "ok": True, "submission": sub})
        except FileParseError as exc:
            results.append({"filename": fname, "ok": False, "error": str(exc)})
        except Exception as exc:
            results.append({"filename": fname, "ok": False, "error": f"Lỗi xử lý file: {exc}"})

    return {"results": results}


@router.post("/{assignment_id}/reextract-metadata")
def reextract_assignment_metadata_route(assignment_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        if get_assignment(conn, assignment_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
        res = resync_all_metadata(conn, assignment_id=assignment_id)
        refreshed = list_submissions_for_assignment(conn, assignment_id)
    return {
        "updated_count": res["updated_submissions"],
        "updated_students": res["updated_students"],
        "submissions": refreshed,
    }


@router.post("/{assignment_id}/import-gdocs")
async def import_gdocs_route(assignment_id: int, payload: GoogleDocsImportRequest) -> dict[str, Any]:
    with get_conn() as conn:
        if get_assignment(conn, assignment_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")

    results: list[dict[str, Any]] = []
    for raw_url in payload.urls:
        url = (raw_url or "").strip()
        if not url:
            continue
        try:
            doc_bytes, suggested_name = await fetch_google_doc_docx(url)
            parsed = parse_docx_bytes(doc_bytes)
            sub = _ingest_parsed_submission(
                assignment_id=assignment_id,
                filename=suggested_name,
                source_type="gdoc",
                parsed_text=parsed.text,
                font_anomalies=parsed.font_anomalies,
            )
            results.append({"url": url, "filename": suggested_name, "ok": True, "submission": sub})
        except (GoogleDocsAccessError, FileParseError) as exc:
            results.append({"url": url, "ok": False, "error": str(exc)})
        except Exception as exc:
            results.append({"url": url, "ok": False, "error": f"Lỗi nhập Google Docs: {exc}"})

    return {"results": results}


@router.post("/{assignment_id}/load-demo-samples")
def load_demo_samples_route(assignment_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        if get_assignment(conn, assignment_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")

    sample_dir = PROJECT_ROOT / "sample_data"
    demo_files = sorted(sample_dir.glob("*.docx")) if sample_dir.exists() else []
    if not demo_files:
        raise HTTPException(status_code=404, detail="Không tìm thấy file .docx mẫu trong thư mục sample_data/.")

    results: list[dict[str, Any]] = []
    for path in demo_files:
        try:
            parsed = parse_docx_bytes(path.read_bytes())
            sub = _ingest_parsed_submission(
                assignment_id=assignment_id,
                filename=path.name,
                source_type="docx",
                parsed_text=parsed.text,
                font_anomalies=parsed.font_anomalies,
            )
            results.append({"filename": path.name, "ok": True, "submission": sub})
        except Exception as exc:
            results.append({"filename": path.name, "ok": False, "error": str(exc)})

    return {"results": results}


@router.post("/{assignment_id}/batch/start")
async def start_batch_route(assignment_id: int, payload: BatchStartRequest | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        if get_assignment(conn, assignment_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
    body = payload or BatchStartRequest()
    return batch_manager.start(
        assignment_id,
        submission_ids=body.submission_ids,
        force_strong=body.force_strong,
    )


@router.post("/{assignment_id}/batch/pause")
async def pause_batch_route(assignment_id: int) -> dict[str, Any]:
    return batch_manager.pause(assignment_id)


@router.post("/{assignment_id}/batch/resume")
async def resume_batch_route(assignment_id: int) -> dict[str, Any]:
    return batch_manager.resume(assignment_id)


@router.post("/{assignment_id}/batch/retry-errors")
async def retry_errors_batch_route(assignment_id: int) -> dict[str, Any]:
    return batch_manager.start(assignment_id, include_errors=True)


@router.get("/{assignment_id}/batch/status")
async def batch_status_route(assignment_id: int) -> dict[str, Any]:
    return batch_manager.get_status(assignment_id)


@router.get("/{assignment_id}/export")
def export_excel_route(
    assignment_id: int,
    include_marked: bool = Query(default=True),
) -> Response:
    with get_conn() as conn:
        assignment = get_assignment(conn, assignment_id)
        if assignment is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt chấm.")
        submissions = list_submissions_for_assignment(conn, assignment_id)

    xlsx_bytes = export_assignment_excel(assignment, submissions, include_marked=include_marked)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", assignment["tieu_de"]).strip("_") or f"assignment_{assignment_id}"
    filename = f"Nestor_{slug}.xlsx"
    encoded = quote(filename)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"{filename}\"; filename*=UTF-8''{encoded}"},
    )
