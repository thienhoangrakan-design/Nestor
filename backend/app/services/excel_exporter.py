from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


def _format_marked_cell(sub: dict[str, Any]) -> str:
    if not sub.get("marked"):
        return ""
    if sub.get("marked_note"):
        return str(sub["marked_note"])
    risk = sub.get("ai_risk_level") or "Cảnh báo"
    flags = sub.get("ai_flagged_passages") or []
    parts = [f"AI: {risk} ({len(flags)} đoạn)"]
    if sub.get("anomaly_flag"):
        parts.append("Nhảy vọt phong độ")
    return " | ".join(parts)


def _format_comment_cell(sub: dict[str, Any]) -> str:
    sections: list[str] = []
    main_review = (sub.get("nhan_xet_gui_sinh_vien") or sub.get("nhan_xet_chi_tiet") or "").strip()
    if main_review:
        sections.append(main_review)

    strengths = sub.get("diem_manh") or []
    if strengths:
        sections.append("Điểm mạnh: " + "; ".join(str(s) for s in strengths))

    improvements = sub.get("diem_can_cai_thien") or []
    if improvements:
        sections.append("Cần cải thiện: " + "; ".join(str(x) for x in improvements))

    errors = sub.get("common_errors") or []
    if errors:
        sections.append("Lỗi cần sửa: " + "; ".join(str(e) for e in errors))

    citations = sub.get("citation_checks") or []
    bad_citations = [
        c for c in citations
        if c.get("status") in ("Sai lệch / Nhầm lẫn", "Nghi vấn bịa đặt")
    ]
    if bad_citations:
        cit_txt = "; ".join(f"{c.get('quote_or_claim', '')} ({c.get('status', '')})" for c in bad_citations)
        sections.append("Lưu ý trích dẫn: " + cit_txt)

    if sub.get("ghi_chu_bai_lam"):
        sections.append("Ghi chú GV: " + str(sub["ghi_chu_bai_lam"]).strip())

    if sub.get("status") == "error" and sub.get("error_message"):
        sections.append("Lỗi xử lý: " + str(sub["error_message"]))

    return "\n".join(sections).strip()


def export_assignment_excel(
    assignment: dict[str, Any],
    submissions: list[dict[str, Any]],
    include_marked: bool = True,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ket qua Nestor"

    if include_marked:
        headers = ["Họ tên", "MSV", "Chuyên ngành", "DOB", "Điểm", "Marked", "Lưu ý / Nhận xét"]
    else:
        headers = ["Họ tên", "MSV", "Chuyên ngành", "DOB", "Điểm", "Lưu ý / Nhận xét"]

    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=11, color="111827")
    marked_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    marked_font = Font(name="Calibri", size=11, bold=True, color="92400E")
    thin_side = Side(style="thin", color="D1D5DB")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(headers)
    ws.row_dimensions[1].height = 28
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = cell_border

    for row_idx, sub in enumerate(submissions, start=2):
        ho_ten = sub.get("extracted_ho_ten") or ""
        msv = sub.get("msv") or sub.get("extracted_msv") or ""
        chuyen_nganh = sub.get("extracted_chuyen_nganh") or ""
        dob = sub.get("extracted_dob") or ""
        score = sub.get("diem_so") if sub.get("diem_so") is not None else sub.get("diem_de_xuat")
        comment_text = _format_comment_cell(sub)

        if include_marked:
            marked_text = _format_marked_cell(sub)
            row_values = [ho_ten, msv, chuyen_nganh, dob, score, marked_text, comment_text]
        else:
            row_values = [ho_ten, msv, chuyen_nganh, dob, score, comment_text]

        ws.append(row_values)

        for col_idx, val in enumerate(row_values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.font = body_font
            cell.border = cell_border
            horiz = "center" if headers[col_idx - 1] in ("MSV", "DOB", "Điểm") else "left"
            cell.alignment = Alignment(horizontal=horiz, vertical="top", wrap_text=True)

            if headers[col_idx - 1] == "Điểm" and isinstance(val, (int, float)):
                cell.number_format = "0.00"

            if include_marked and headers[col_idx - 1] == "Marked" and val:
                cell.fill = marked_fill
                cell.font = marked_font

        line_breaks = comment_text.count("\n") + 1
        est_lines = max(line_breaks, (len(comment_text) // 55) + 1)
        ws.row_dimensions[row_idx].height = max(22, min(180, est_lines * 15 + 6))

    max_widths = {
        "Họ tên": 26,
        "MSV": 16,
        "Chuyên ngành": 24,
        "DOB": 14,
        "Điểm": 10,
        "Marked": 28,
        "Lưu ý / Nhận xét": 62,
    }
    min_widths = {
        "Họ tên": 18,
        "MSV": 13,
        "Chuyên ngành": 16,
        "DOB": 12,
        "Điểm": 9,
        "Marked": 18,
        "Lưu ý / Nhận xét": 38,
    }

    for col_idx, header_name in enumerate(headers, start=1):
        col_letter = get_column_letter(col_idx)
        longest = len(header_name)
        for r in range(2, len(submissions) + 2):
            val = ws.cell(row=r, column=col_idx).value
            if val is None:
                continue
            for part in str(val).splitlines():
                longest = max(longest, len(part))
        width = max(min_widths.get(header_name, 12), min(max_widths.get(header_name, 40), longest + 4))
        ws.column_dimensions[col_letter].width = width

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(submissions) + 1)}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
