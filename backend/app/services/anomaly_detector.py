from __future__ import annotations

import sqlite3
from typing import Any

from app.database import find_student_by_name, get_prior_submissions_for_student, get_student


def detect_longitudinal_anomaly(
    conn: sqlite3.Connection,
    msv: str,
    ho_ten: str,
    layer1: dict[str, Any],
    exclude_submission_id: int | None = None,
) -> dict[str, Any]:
    student = get_student(conn, msv) if (msv or "").strip() else None
    if student is None and (ho_ten or "").strip():
        student = find_student_by_name(conn, ho_ten)

    prior = get_prior_submissions_for_student(
        conn,
        msv=msv,
        ho_ten=ho_ten,
        exclude_submission_id=exclude_submission_id,
    )

    reasons: list[str] = []
    prior_summary: list[dict[str, Any]] = []
    prior_excerpt = ""

    scores_normalized: list[float] = []
    hist_burstiness: list[float] = []
    hist_avg_lens: list[float] = []

    for sub in prior:
        scale = float(sub.get("thang_diem") or 10.0)
        raw_score = sub.get("diem_so")
        norm_score = (float(raw_score) / scale * 10.0) if raw_score is not None and scale > 0 else None
        if norm_score is not None:
            scores_normalized.append(norm_score)
        if sub.get("burstiness_std"):
            hist_burstiness.append(float(sub["burstiness_std"]))
        if sub.get("avg_sentence_len"):
            hist_avg_lens.append(float(sub["avg_sentence_len"]))
        prior_summary.append(
            {
                "id": sub["id"],
                "assignment_title": sub.get("assignment_title", ""),
                "diem_so": raw_score,
                "thang_diem": scale,
                "avg_sentence_len": sub.get("avg_sentence_len", 0.0),
                "burstiness_std": sub.get("burstiness_std", 0.0),
                "ai_risk_level": sub.get("ai_risk_level", ""),
                "marked": sub.get("marked", 0),
                "common_errors": sub.get("common_errors", []),
            }
        )

    if prior:
        prior_excerpt = (prior[-1].get("raw_text") or "")[:900]

    new_risk = int(layer1.get("layer1_risk_score", 0))
    new_cv = float(layer1.get("burstiness_cv", 1.0))
    new_burst = float(layer1.get("burstiness_std", 0.0))
    new_avg_len = float(layer1.get("avg_sentence_len", 0.0))
    has_ai_surface_signal = (
        new_risk >= 28
        or new_cv < 0.35
        or int(layer1.get("em_dash_count", 0)) >= 2
        or int(layer1.get("font_anomaly_count", 0)) >= 1
        or int(layer1.get("cliche_total_count", 0)) >= 3
        or int(layer1.get("zero_width_count", 0)) > 0
    )

    if student and student.get("muc_do_chu_y") == "can_theo_doi_ky" and has_ai_surface_signal:
        reasons.append("Sinh viên thuộc diện 'Cần theo dõi kỹ' và bài mới có nhiều chỉ dấu văn phong mượt đều/copy-paste.")

    if scores_normalized:
        avg_prev_score = sum(scores_normalized) / len(scores_normalized)
        if avg_prev_score <= 6.5 and has_ai_surface_signal:
            reasons.append(
                f"Điểm trung bình các bài trước còn thấp ({avg_prev_score:.2f}/10), nhưng bài mới đột ngột trơn tru kèm chỉ số nghi vấn Lớp 1 ({new_risk}/100)."
            )

    if hist_avg_lens and new_avg_len > 0:
        base_len = sum(hist_avg_lens) / len(hist_avg_lens)
        if (new_avg_len - base_len) >= 6.5 and has_ai_surface_signal:
            reasons.append(
                f"Độ dài câu trung bình tăng vọt từ {base_len:.1f} từ lên {new_avg_len:.1f} từ/câu."
            )

    if hist_burstiness and new_burst > 0:
        base_burst = sum(hist_burstiness) / len(hist_burstiness)
        if (base_burst - new_burst) >= 4.5 and has_ai_surface_signal:
            reasons.append(
                f"Độ biến thiên câu (Burstiness SD) tụt mạnh từ {base_burst:.1f} xuống {new_burst:.1f} (đều tăm tắp bất thường)."
            )

    if any(p.get("marked") for p in prior_summary) and has_ai_surface_signal:
        reasons.append("Sinh viên từng bị gắn cờ Marked ở bài trước.")

    anomaly_flag = len(reasons) > 0
    return {
        "anomaly_flag": anomaly_flag,
        "anomaly_reason": " ".join(reasons),
        "strict_mode": anomaly_flag,
        "student_profile": student,
        "prior_submissions_summary": prior_summary,
        "prior_excerpt": prior_excerpt,
    }
