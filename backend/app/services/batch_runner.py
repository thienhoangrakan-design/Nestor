from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.database import (
    get_assignment,
    get_conn,
    get_samples_by_ids,
    get_submission,
    list_memory_rules,
    list_submissions_for_assignment,
    load_settings,
    update_submission_fields,
)
from app.services.anomaly_detector import detect_longitudinal_anomaly
from app.services.brain_manager import grade_with_nestor
from app.services.layer1_analyzer import analyze_layer1


async def grade_single_submission(submission_id: int, force_strong: bool = False) -> dict[str, Any]:
    with get_conn() as conn:
        sub = get_submission(conn, submission_id)
        if sub is None:
            raise ValueError(f"Không tìm thấy bài nộp #{submission_id}")
        assignment = get_assignment(conn, sub["assignment_id"])
        if assignment is None:
            raise ValueError(f"Không tìm thấy đợt chấm #{sub['assignment_id']}")
        settings = load_settings(conn)
        memory_rules = list_memory_rules(conn, active_only=True)
        sample_essays = get_samples_by_ids(conn, assignment.get("sample_ids", []))

        existing_l1 = sub.get("layer1_metrics") or {}
        layer1 = existing_l1 if existing_l1 else analyze_layer1(sub.get("raw_text", ""))

        msv = (sub.get("msv") or sub.get("extracted_msv") or "").strip()
        ho_ten = (sub.get("extracted_ho_ten") or "").strip()
        anomaly_info = detect_longitudinal_anomaly(
            conn,
            msv=msv,
            ho_ten=ho_ten,
            layer1=layer1,
            exclude_submission_id=submission_id,
        )
        # Do not flag a student as jumping in performance when re-submitting/re-testing the same essay text
        cur_sig = " ".join((sub.get("raw_text") or "").split())[:400].lower()
        prev_sig = " ".join((anomaly_info.get("prior_excerpt") or "").split())[:400].lower()
        if cur_sig and prev_sig and cur_sig == prev_sig:
            anomaly_info["anomaly_flag"] = False
            anomaly_info["anomaly_reason"] = ""
            anomaly_info["strict_mode"] = False

        update_submission_fields(
            conn,
            submission_id,
            {
                "status": "grading",
                "error_message": "",
                "word_count": layer1.get("word_count", 0),
                "sentence_count": layer1.get("sentence_count", 0),
                "avg_sentence_len": layer1.get("avg_sentence_len", 0.0),
                "burstiness_std": layer1.get("burstiness_std", 0.0),
                "punctuation_ratio": layer1.get("punctuation_ratio", 0.0),
                "layer1_metrics": layer1,
                "anomaly_flag": 0,
                "anomaly_reason": "",
                "strict_mode_used": 0,
            },
        )

    try:
        result = await grade_with_nestor(
            settings=settings,
            assignment=assignment,
            submission_text=sub.get("raw_text", ""),
            layer1=layer1,
            memory_rules=memory_rules,
            sample_essays=sample_essays,
            anomaly_info=anomaly_info,
            force_strong=force_strong,
            strict_mode=bool(anomaly_info["strict_mode"]),
        )
    except Exception as exc:
        err_msg = str(exc).strip() or f"{type(exc).__name__}: Lỗi không xác định khi chấm bài."
        with get_conn() as conn:
            updated = update_submission_fields(
                conn,
                submission_id,
                {"status": "error", "error_message": err_msg},
            )
        return updated or {}

    risk_level = result["ai_risk_level"]
    auto_marked = 1 if (risk_level in ("Trung bình", "Cao") or anomaly_info["anomaly_flag"]) else 0
    marked_parts = []
    if risk_level in ("Trung bình", "Cao"):
        marked_parts.append(f"Nghi vấn AI: {risk_level} ({len(result['ai_flagged_passages'])} đoạn)")
    if anomaly_info["anomaly_flag"]:
        marked_parts.append("Nhảy vọt phong độ")

    with get_conn() as conn:
        updated = update_submission_fields(
            conn,
            submission_id,
            {
                "status": "completed",
                "error_message": "",
                "brain_used": result["brain_used"],
                "model_used": result["model_used"],
                "diem_de_xuat": result["diem_de_xuat"],
                "diem_so": result["diem_de_xuat"],
                "rubric_breakdown": result["rubric_breakdown"],
                "common_errors": result["common_errors"],
                "diem_manh": result.get("diem_manh", []),
                "diem_can_cai_thien": result.get("diem_can_cai_thien", []),
                "goi_y_sua_bai": result.get("goi_y_sua_bai", []),
                "nhan_xet_chi_tiet": result["nhan_xet_chi_tiet"],
                "nhan_xet_gui_sinh_vien": result.get("nhan_xet_gui_sinh_vien") or result["nhan_xet_chi_tiet"],
                "citation_checks": result["citation_checks"],
                "ai_risk_level": risk_level,
                "ai_summary": result["ai_summary"],
                "ai_flagged_passages": result["ai_flagged_passages"],
                "oral_questions": result["oral_questions"],
                "grounding_sources": result["grounding_sources"],
                "anomaly_flag": 1 if anomaly_info["anomaly_flag"] else 0,
                "anomaly_reason": anomaly_info["anomaly_reason"],
                "strict_mode_used": 1 if anomaly_info["strict_mode"] else 0,
                "marked": auto_marked,
                "marked_note": " | ".join(marked_parts),
            },
        )
    return updated or {}


@dataclass
class BatchJobState:
    assignment_id: int
    running: bool = False
    paused: bool = False
    total: int = 0
    done: int = 0
    errors: int = 0
    current_submission_id: int | None = None
    current_file: str = ""
    task: asyncio.Task[Any] | None = None
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.pause_event.set()


class BatchManager:
    def __init__(self) -> None:
        self._jobs: dict[int, BatchJobState] = {}

    def get_status(self, assignment_id: int) -> dict[str, Any]:
        with get_conn() as conn:
            subs = list_submissions_for_assignment(conn, assignment_id)
        total = len(subs)
        completed = sum(1 for s in subs if s["status"] == "completed")
        err_cnt = sum(1 for s in subs if s["status"] == "error")
        pending = sum(1 for s in subs if s["status"] in ("pending", "grading"))
        job = self._jobs.get(assignment_id)
        return {
            "assignment_id": assignment_id,
            "running": bool(job and job.running),
            "paused": bool(job and job.paused),
            "total": total,
            "completed": completed,
            "errors": err_cnt,
            "pending": pending,
            "job_total": job.total if job else 0,
            "job_done": job.done if job else 0,
            "current_submission_id": job.current_submission_id if job else None,
            "current_file": job.current_file if job else "",
        }

    def start(
        self,
        assignment_id: int,
        submission_ids: list[int] | None = None,
        force_strong: bool = False,
        include_errors: bool = False,
    ) -> dict[str, Any]:
        existing = self._jobs.get(assignment_id)
        if existing and existing.running:
            if existing.paused:
                existing.paused = False
                existing.pause_event.set()
            return self.get_status(assignment_id)

        with get_conn() as conn:
            subs = list_submissions_for_assignment(conn, assignment_id)
            settings = load_settings(conn)
            try:
                max_conc = max(1, min(4, int(settings.get("max_concurrency", "2"))))
            except ValueError:
                max_conc = 2

        brain_mode = settings.get("brain_mode", "auto_online_first")
        # Cap concurrency to 1 for Gemini (strict RPM limits) and Local GGUF (single-slot llama-server)
        if brain_mode in ("gemini", "local_gguf", "auto_online_first"):
            max_conc = 1

        if submission_ids is not None:
            id_set = set(submission_ids)
            targets = [s for s in subs if s["id"] in id_set]
        elif include_errors:
            # Also recover stale 'grading' submissions left behind after an interrupted run
            targets = [s for s in subs if s["status"] in ("pending", "error", "grading")]
        else:
            targets = [s for s in subs if s["status"] in ("pending", "grading")]

        job = BatchJobState(assignment_id=assignment_id, running=True, paused=False, total=len(targets))
        self._jobs[assignment_id] = job

        async def _worker_loop() -> None:
            sem = asyncio.Semaphore(max_conc)

            async def _run_one(sub_item: dict[str, Any]) -> None:
                await job.pause_event.wait()
                async with sem:
                    await job.pause_event.wait()
                    job.current_submission_id = sub_item["id"]
                    job.current_file = sub_item.get("source_name") or sub_item.get("extracted_ho_ten") or f"#{sub_item['id']}"
                    res: dict[str, Any] = {}
                    try:
                        res = await grade_single_submission(sub_item["id"], force_strong=force_strong)
                        if res.get("status") == "error":
                            job.errors += 1
                    except Exception:
                        job.errors += 1
                    finally:
                        job.done += 1
                    if res.get("brain_used") == "gemini" and job.done < job.total:
                        await asyncio.sleep(0.6)

            try:
                await asyncio.gather(*(_run_one(item) for item in targets))
            finally:
                job.running = False
                job.paused = False
                job.current_submission_id = None
                job.current_file = ""

        job.task = asyncio.create_task(_worker_loop())
        return self.get_status(assignment_id)

    def pause(self, assignment_id: int) -> dict[str, Any]:
        job = self._jobs.get(assignment_id)
        if job and job.running:
            job.paused = True
            job.pause_event.clear()
        return self.get_status(assignment_id)

    def resume(self, assignment_id: int) -> dict[str, Any]:
        job = self._jobs.get(assignment_id)
        if job and job.running:
            job.paused = False
            job.pause_event.set()
        return self.get_status(assignment_id)

    def cancel(self, assignment_id: int) -> None:
        job = self._jobs.pop(assignment_id, None)
        if job:
            job.paused = False
            job.pause_event.set()
            job.running = False
            if job.task and not job.task.done():
                job.task.cancel()

    def cancel_all(self) -> None:
        for asg_id in list(self._jobs.keys()):
            self.cancel(asg_id)


batch_manager = BatchManager()
