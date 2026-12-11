from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def _clean_field(val: str) -> str:
    val = re.sub(r"[\t\r\n]+", " ", val or "")
    return re.sub(r"\s{2,}", " ", val).strip(" :-|–—\u200b")


def extract_student_metadata(text: str, filename: str = "") -> dict[str, Any]:
    head = (text or "")[:2200]
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()]

    ho_ten = ""
    msv = ""
    chuyen_nganh = ""
    dob = ""

    name_patterns = [
        r"(?:Họ\s*(?:và|&)?\s*tên|Sinh\s*viên(?:\s*thực\s*hiện)?|Học\s*viên|SVTH|HVTH|Người\s*thực\s*hiện|Tác\s*giả)\s*[:\-–]\s*([^\n|]{2,65})",
    ]
    msv_patterns = [
        r"(?:MSSV|MSV|Mã\s*(?:số\s*)?(?:sinh\s*viên|học\s*viên)|Mã\s*SV|Mã\s*HV|Student\s*ID)\s*[:\-–]?\s*([A-Za-z0-9\-_.]{4,24})",
    ]
    major_patterns = [
        r"(?:Chuyên\s*ngành|Ngành\s*học|Ngành|Khoa|Lớp)\s*[:\-–]\s*([^\n|]{2,70})",
    ]
    dob_patterns = [
        r"(?:Ngày\s*sinh|Năm\s*sinh|DOB|Date\s*of\s*birth|Sinh\s*ngày)\s*[:\-–]\s*([0-9]{1,2}[\/\-\.][0-9]{1,2}[\/\-\.][0-9]{2,4}|[0-9]{4})",
    ]

    for line in lines[:35]:
        for seg in [s.strip() for s in line.split("|")]:
            if not ho_ten:
                for pat in name_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        candidate = _clean_field(m.group(1))
                        candidate = re.split(r"(?:MSSV|MSV|Mã\s*SV|Ngày\s*sinh|Chuyên\s*ngành)\b", candidate, maxsplit=1, flags=re.IGNORECASE)[0]
                        ho_ten = _clean_field(candidate)
                        break

            if not msv:
                for pat in msv_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        msv = _clean_field(m.group(1)).upper()
                        break

            if not chuyen_nganh:
                for pat in major_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        candidate = _clean_field(m.group(1))
                        candidate = re.split(r"(?:Ngày\s*sinh|DOB|MSSV|MSV)\b", candidate, maxsplit=1, flags=re.IGNORECASE)[0]
                        chuyen_nganh = _clean_field(candidate)
                        break

            if not dob:
                for pat in dob_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        dob = _clean_field(m.group(1))
                        break

    if filename:
        stem = Path(filename).stem
        tokens = [t for t in re.split(r"[_\-]+", stem) if t.strip()]
        if not msv:
            for tok in tokens:
                if re.fullmatch(r"[A-Za-z]{0,4}\d{5,14}", tok.strip()):
                    msv = tok.strip().upper()
                    break
        if not ho_ten:
            for tok in tokens:
                if re.search(r"\d", tok):
                    continue
                if re.search(r"[a-zà-ỹ][A-ZÀ-Ỹ]", tok):
                    spaced = re.sub(r"([a-zà-ỹ])([A-ZÀ-Ỹ])", r"\1 \2", tok)
                    if 2 <= len(spaced.split()) <= 5:
                        ho_ten = spaced.strip()
                        break

    missing_fields: list[str] = []
    if not ho_ten:
        missing_fields.append("Họ tên")
    if not msv:
        missing_fields.append("MSV")

    return {
        "extracted_ho_ten": ho_ten,
        "extracted_msv": msv,
        "extracted_chuyen_nganh": chuyen_nganh,
        "extracted_dob": dob,
        "metadata_missing": len(missing_fields) > 0,
        "missing_fields": missing_fields,
    }
