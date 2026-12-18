from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any


def _clean_field(val: str) -> str:
    val = re.sub(r"[\t\r\n]+", " ", val or "")
    return re.sub(r"\s{2,}", " ", val).strip(" :-|–—\u200b[]()")


def _strip_vi_accents(text: str) -> str:
    s = (text or "").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


_ACCENTED_VOWEL_LOWER = r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]"
_ACCENTED_VOWEL_UPPER = r"[ÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
_VI_CHAR_ALL = r"[a-zA-ZàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ]"
_ACCENTED_VOWEL_TAIL = rf"(?:{_ACCENTED_VOWEL_LOWER}|{_ACCENTED_VOWEL_UPPER}){_VI_CHAR_ALL}*"

_BROKEN_PDF_VI_SAFE_RE = re.compile(
    rf"\b(Ngh|NGH|Tr|TR|Th|TH|Ng|NG|Nh|NH|Ph|PH|Kh|KH|Ch|CH|Gh|GH|Qu|QU|Gi|GI|ngh|tr|th|ng|nh|ph|kh|ch|gh|qu|gi|[BCDĐGHKLMNPQRSTVXbcdfghklmnpqrstvxđ])\s+({_ACCENTED_VOWEL_TAIL})"
)
_BROKEN_PDF_VI_GLIDE_RE = re.compile(
    rf"\b((?:H|Q|T|Kh|Ch|N|Th|X|D|L|h|q|t|kh|ch|n|th|x|d|l)(?:uy|UY|u|U))\s+([ềếểễệỀẾỂỄỆ]{_VI_CHAR_ALL}*)"
)
_BROKEN_PDF_VI_UO_RE = re.compile(
    rf"\b((?:H|Tr|Th|Ng|Nh|Ph|Ch|Kh|L|C|D|T|S|X|V|Đ|h|tr|th|ng|nh|ph|ch|kh|l|c|d|t|s|x|v|đ)[ưƯ])\s+([ơờớởỡợƠỜỚỞỠỢ]{_VI_CHAR_ALL}+)"
)

_INSTRUCTOR_LINE_RE = re.compile(
    r"(?:Giảng\s*viên|GVHD|Cán\s*bộ\s*hướng\s*dẫn|Người\s*hướng\s*dẫn|Hướng\s*dẫn\s*khoa\s*học|Trưởng\s*khoa|Chủ\s*tịch\s*hội\s*đồng)\b",
    flags=re.IGNORECASE,
)

_STANDALONE_LABEL_RE = re.compile(
    r"^(?:Họ\s*(?:và|&)?\s*tên(?:\s*(?:sinh\s*viên|học\s*viên|SV|HV))?|Sinh\s*viên(?:\s*thực\s*hiện)?|Học\s*viên(?:\s*thực\s*hiện)?|SVTH|HVTH|Người\s*thực\s*hiện|"
    r"MSSV|MSV|MSHV|Mã\s*(?:số\s*)?(?:sinh\s*viên|học\s*viên)|Mã\s*SV|Mã\s*HV|Student\s*ID|"
    r"(?:Khóa|Khoá)\s*/\s*Ng[h]?ành(?:\s*đào\s*tạo)?|Ng[h]?ành(?:\s*học|\s*đào\s*tạo)?(?:\s*/\s*(?:khóa|khoá))?|Chuyên\s*ngành|Khoa|Khóa|Khoá|Lớp(?:\s*học\s*phần|\s*hành\s*chính)?|"
    r"Học\s*phần|Mã\s*học\s*phần|Ngày\s*sinh|Năm\s*sinh|DOB|Giảng\s*viên(?:\s*hướng\s*dẫn)?)\s*[:\-–]?$",
    flags=re.IGNORECASE,
)

_COMMON_VN_SURNAMES = {
    "nguyen", "tran", "le", "pham", "hoang", "huynh", "phan", "vu", "vo", "dang",
    "bui", "do", "ho", "ngo", "duong", "ly", "trinh", "dinh", "doan", "dao", "mai",
    "cao", "luong", "truong", "ha", "lam", "vuong", "chu", "luu", "ta", "to", "thai",
    "tang", "quach", "chau", "bach", "kieu", "tong", "la", "van", "dam", "phung",
    "du", "giang", "huy", "nghiem", "ton", "mac", "khong", "han", "au", "vi", "cu",
}

_FILENAME_NOISE_PHRASES = (
    "tieu luan cuoi ky", "tieu luan cuoi ki", "tieu luan ket thuc hoc phan",
    "bao cao san pham cuoi ky", "bao cao san pham cuoi ki", "bao cao cuoi ky", "bao cao cuoi ki",
    "to chuc hoat dong trai nghiem", "trong day hoc ngu van", "o truong pho thong",
    "tieu luan", "bao cao", "cuoi ky", "cuoi ki", "giua ky", "giua ki",
    "hoc phan", "san pham", "bai tap lon", "bai tap", "bai lam", "nop bai", "bai van",
    "su pham ngu van", "sp ngu van", "ngu van", "van hoc", "su pham", "dai hoc",
    "hoat dong trai nghiem", "trai nghiem", "pho thong", "thuc hanh", "chuyen de",
    "de tai", "phan tich", "cam nhan", "nghien cuu", "luan van", "khoa luan",
    "truyen kieu", "chi pheo", "ai suspect", "da nen", "ban nhap", "day hoc",
    "ket thuc", "sinh vien thuc hien", "sinh vien", "hoc vien", "ho va ten", "ho ten",
    "ma sinh vien", "mssv", "msv", "mshv", "btl", "tlck", "gv", "gvhd", "final",
    "essay", "report", "draft", "copy", "sua", "chinh sua", "nop", "full",
)

_FILENAME_NOISE_TOKENS = {
    "tieu", "luan", "bao", "cuoi", "ky", "ki", "giua", "hoc", "phan",
    "san", "bai", "tap", "lon", "nop", "ngu", "su",
    "sp", "dai", "pho", "thong", "thuc", "hanh", "chuyen", "de",
    "sinh", "vien", "msv", "mssv", "mshv", "sv", "hv", "nhom", "lop", "khoa",
    "nganh", "doc", "docx", "pdf", "final", "essay", "report", "draft", "copy",
    "btl", "tlck", "gvhd", "thpt", "thcs", "vnu", "ued", "hnue",
    "suspect", "test", "sample", "mau", "tchdtn", "hdtn", "tchd", "nen",
}

_NON_NAME_PHRASES = (
    "hoat dong trai nghiem", "to chuc hoat dong", "day hoc", "ngu van",
    "tieu luan", "bao cao", "hoc phan", "truong pho thong", "dai hoc",
    "su pham", "chuyen de", "ban nhap", "da nen", "lop hoc phan",
    "giang vien", "khoa hoc", "chuong trinh", "giao duc",
)


def _repair_pdf_spaced_vietnamese(text: str) -> str:
    if not text:
        return ""
    repaired = unicodedata.normalize("NFC", text)
    repaired = _BROKEN_PDF_VI_GLIDE_RE.sub(r"\1\2", repaired)
    repaired = _BROKEN_PDF_VI_UO_RE.sub(r"\1\2", repaired)
    repaired = _BROKEN_PDF_VI_SAFE_RE.sub(r"\1\2", repaired)
    return re.sub(r"\s{2,}", " ", repaired).strip()


def has_broken_vi_spacing(text: str) -> bool:
    if not text:
        return False
    norm = re.sub(r"\s{2,}", " ", unicodedata.normalize("NFC", text)).strip()
    return _repair_pdf_spaced_vietnamese(norm) != norm


def _normalize_person_name_case(name: str) -> str:
    cleaned = re.sub(r"\s{2,}", " ", unicodedata.normalize("NFC", name or "")).strip()
    if not cleaned:
        return ""
    words = cleaned.split()
    # Convert ALL-CAPS names (e.g. "LÊ HẢI ANH", "HOÀNG TRÀ MY") to Title Case
    letters = [c for c in cleaned if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        return " ".join(w[0].upper() + w[1:].lower() if len(w) > 1 else w.upper() for w in words)
    return cleaned


def _merge_split_label_lines(lines: list[str]) -> list[str]:
    merged: list[str] = []
    i = 0
    while i < len(lines):
        cur = lines[i]
        # Detect parallel 2-column PDF table layout: N>=2 consecutive standalone labels
        # followed by corresponding value lines (e.g. "Họ và tên:" / "Mã sinh viên:" ... "Trần Trà My" / "23010258")
        if _STANDALONE_LABEL_RE.match(cur):
            label_end = i
            while label_end < len(lines) and _STANDALONE_LABEL_RE.match(lines[label_end]):
                label_end += 1
            num_labels = label_end - i
            if num_labels >= 2:
                labels = lines[i:label_end]
                # Collect value lines after the label block (merge wrapped lines when a value overflows)
                val_lines = lines[label_end : label_end + num_labels + 3]
                # Try simple 1-to-1 pairing from the bottom if a top value wrapped across 2 lines
                # Find where an MSV-like line appears if the last label is MSV
                if val_lines:
                    last_lbl_is_msv = bool(re.search(r"(?:MSSV|MSV|Mã\s*(?:số\s*)?sinh\s*viên)", labels[-1], flags=re.IGNORECASE))
                    paired: list[str] = []
                    if last_lbl_is_msv:
                        msv_idx = next((k for k, v in enumerate(val_lines) if _looks_like_msv_token(v)), None)
                        if msv_idx is not None and msv_idx >= num_labels - 1:
                            # Align from the MSV anchor backwards
                            start_offset = msv_idx - (num_labels - 1)
                            for li, lbl in enumerate(labels):
                                vi = start_offset + li
                                if 0 <= vi < len(val_lines):
                                    sep = " " if lbl.endswith((":", "-", "–")) else ": "
                                    paired.append(f"{lbl}{sep}{val_lines[vi]}")
                            if paired:
                                merged.extend(paired)
                                i = label_end + msv_idx + 1
                                continue
                    # Otherwise keep labels unpaired rather than mis-attaching the last label to the first value
                    merged.extend(labels)
                    i = label_end
                    continue

        if i + 1 < len(lines):
            nxt = lines[i + 1]
            # Handle 3-line PDF layout: "Giảng viên" / ":" / "PGS.TS..."
            if nxt in (":", "-", "–") and i + 2 < len(lines):
                merged.append(f"{cur.rstrip(' :-–')} : {lines[i + 2]}")
                i += 3
                continue
            # Handle 2-line PDF layout: "Sinh viên thực hiện" / ": Trịnh Khánh Huyền"
            if re.match(r"^[:\-–]\s*\S", nxt):
                merged.append(f"{cur.rstrip(' :-–')} {nxt}")
                i += 2
                continue
            # Handle standalone label line followed directly by value line
            if _STANDALONE_LABEL_RE.match(cur) and not _STANDALONE_LABEL_RE.match(nxt):
                sep = " " if cur.endswith((":", "-", "–")) else ": "
                merged.append(f"{cur}{sep}{nxt}")
                i += 2
                continue
        merged.append(cur)
        i += 1
    return merged


def _looks_like_msv_token(tok: str) -> str:
    t = tok.strip(" ()[].,;:-–_")
    if not t or len(t) < 5 or len(t) > 16:
        return ""
    # Reject years like 2023, 2025, 2026
    if re.fullmatch(r"(?:19|20)\d{2}", t):
        return ""
    # Pure digits 6-14 chars (typical MSV like 23010244, 2156010042)
    if re.fullmatch(r"\d{6,14}", t):
        return t
    # Reject cohort codes like QH2023S, K68, D21
    if re.fullmatch(r"QH\d{4}[A-Za-z]?", t, flags=re.IGNORECASE):
        return ""
    # Reject short course codes like TMT3012 unless prefixed by SV/MSV
    if re.fullmatch(r"[A-Za-z]{2,4}\d{3,4}", t) and not t.upper().startswith(("SV", "HV")):
        return ""
    # Structured university IDs e.g. B21DCNV045, SV23010244, 23QH0102
    if re.fullmatch(r"(?:[A-Za-z]{1,4}\d{5,12}|[A-Za-z]\d{2}[A-Za-z]{2,5}\d{3,5}|\d{2}[A-Za-z]{1,4}\d{4,8})", t):
        return t.upper()
    return ""


def _split_camel_case(tok: str) -> str:
    if not tok:
        return tok
    out: list[str] = [tok[0]]
    for ch in tok[1:]:
        prev = out[-1]
        if prev.isalpha() and prev.islower() and ch.isalpha() and ch.isupper():
            out.append(" ")
        out.append(ch)
    return "".join(out)


def _extract_letter_words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text or "")


def is_plausible_person_name(name: str) -> bool:
    """Validate that an extracted string looks like a real student name, not a course title or filename noise."""
    cleaned = _clean_field(name)
    if not cleaned:
        return False
    if "." in cleaned or "/" in cleaned or any(ch.isdigit() for ch in cleaned):
        return False
    words = _extract_letter_words(cleaned)
    if len(words) < 2 or len(words) > 5:
        return False
    if any(len(w) == 1 for w in words):
        return False
    ascii_norm = " ".join(_strip_vi_accents(w).lower() for w in words)
    if any(phrase in ascii_norm for phrase in _NON_NAME_PHRASES):
        return False
    noise_hits = sum(1 for w in words if _strip_vi_accents(w).lower() in _FILENAME_NOISE_TOKENS)
    if noise_hits >= 2 or (len(words) == 2 and noise_hits >= 1):
        return False
    return True


def _clean_major_field(val: str) -> str:
    s = _repair_pdf_spaced_vietnamese(_clean_field(val))
    s = _split_camel_case(s)
    s = re.sub(r"\bNgữ\s*văn\b", "Ngữ văn", s, flags=re.IGNORECASE)
    s = re.sub(r"\bNghành\b", "Ngành", s, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", s).strip(" :-|–—/")


def normalize_class_name(raw: str) -> str:
    """Normalize diverse student class/cohort strings into clean consistent folder names."""
    s = _clean_major_field(raw)
    if not s:
        return ""
    m_qhs = re.search(r"\bQHS[\s.\-]*(?:20)?(\d{2})[\s.\-]*([A-Za-z0-9]+)\b", s, flags=re.IGNORECASE)
    if m_qhs:
        return f"QHS-20{m_qhs.group(1)}-{m_qhs.group(2).upper()}"
    m_qh = re.search(r"\bQH[\s.\-]*(?:20)?(\d{2})[\s.\-]*([A-Za-z])?\b", s, flags=re.IGNORECASE)
    if m_qh:
        suffix = (m_qh.group(2) or "").upper()
        return f"QH20{m_qh.group(1)}{suffix}"
    if re.search(r"Sư\s*phạm\s*Ngữ\s*văn", s, flags=re.IGNORECASE):
        return "Sư phạm Ngữ văn"
    return re.sub(r"\s{2,}", " ", s).strip(" :-|–—/;,")[:60]


def _clean_candidate_name(raw_seg: str) -> str:
    s = _repair_pdf_spaced_vietnamese(raw_seg)
    s = _split_camel_case(s)
    # Remove any date/MSV tokens attached
    s = re.sub(r"\b\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4}\b", " ", s)
    s = re.sub(r"\b(?:19|20)\d{2}\b", " ", s)

    # Strip known noise phrases (accent-insensitive) from either end / inside
    ascii_norm = re.sub(r"[^a-z0-9\s]", " ", _strip_vi_accents(s).lower())
    for phrase in sorted(_FILENAME_NOISE_PHRASES, key=len, reverse=True):
        if phrase in ascii_norm:
            # Remove matching word spans from original string proportionally
            pat_words = r"\b" + r"\s+".join(re.escape(w) for w in phrase.split()) + r"\b"
            # Build accent-tolerant word-by-word strip on token list
            orig_words = _extract_letter_words(s)
            norm_words = [_strip_vi_accents(w).lower() for w in orig_words]
            p_words = phrase.split()
            plen = len(p_words)
            if plen <= len(norm_words):
                kept_orig: list[str] = []
                idx = 0
                while idx < len(norm_words):
                    if norm_words[idx : idx + plen] == p_words:
                        idx += plen
                    else:
                        kept_orig.append(orig_words[idx])
                        idx += 1
                s = " ".join(kept_orig)
                ascii_norm = " ".join(_strip_vi_accents(w).lower() for w in kept_orig)
            elif re.search(pat_words, ascii_norm):
                s = ""

    words = [w for w in _extract_letter_words(s) if _strip_vi_accents(w).lower() not in _FILENAME_NOISE_TOKENS]
    if len(words) < 2 or len(words) > 5:
        return ""
    if any(len(w) == 1 for w in words):
        return ""
    # Preserve original Vietnamese capitalization if present; otherwise Title Case
    formatted = " ".join(w if any(c.isupper() for c in w) else w.capitalize() for w in words)
    return formatted


def _score_vn_name(name: str) -> int:
    if not name:
        return -1
    words = name.split()
    if len(words) < 2 or len(words) > 5:
        return -1
    first_norm = _strip_vi_accents(words[0]).lower()
    score = 0
    if first_norm in _COMMON_VN_SURNAMES:
        score += 5
    elif any(_strip_vi_accents(w).lower() in _COMMON_VN_SURNAMES for w in words[:2]):
        score += 2
    # Vietnamese diacritics strongly indicate real Vietnamese human name
    if _strip_vi_accents(name) != name:
        score += 3
    if 3 <= len(words) <= 4:
        score += 3
    elif len(words) == 2:
        score += 1
    if all(w[0].isupper() for w in words):
        score += 1
    return score


def _extract_metadata_from_filename(filename: str) -> dict[str, str]:
    if not filename:
        return {"ho_ten": "", "msv": "", "chuyen_nganh": "", "dob": ""}

    raw_name = unicodedata.normalize("NFC", filename.strip())
    # Strip extension robustly even with trailing/internal spaces like ". pdf"
    stem = re.sub(r"\.\s*(?:pdf|docx?)$", "", Path(raw_name).name, flags=re.IGNORECASE).strip()
    stem = _repair_pdf_spaced_vietnamese(stem)

    dob = ""
    m_dob = re.search(r"\b(\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2})\b", stem)
    if m_dob:
        dob = m_dob.group(1)

    chuyen_nganh = ""
    if re.search(r"(?:SP|Sư\s*phạm|Su\s*pham)\s*Ngữ\s*văn|Ngữ\s*văn|Ngu\s*van", stem, flags=re.IGNORECASE):
        chuyen_nganh = "Sư phạm Ngữ văn" if re.search(r"\bSP\b|Sư\s*phạm|Su\s*pham", stem, flags=re.IGNORECASE) else "Ngữ văn"
    else:
        m_cohort = re.search(r"\b(QH\d{4}[A-Za-z]?)\b", stem, flags=re.IGNORECASE)
        if m_cohort:
            chuyen_nganh = m_cohort.group(1).upper()

    # Find MSV across delimiter chunks
    msv = ""
    all_tokens = [t for t in re.split(r"[\s_\-|–—.,()\[\]]+", stem) if t.strip()]
    # Prefer longer pure-digit MSV (7-14 digits) first, then alphanumeric IDs
    for tok in all_tokens:
        if re.fullmatch(r"\d{7,14}", tok):
            msv = tok
            break
    if not msv:
        for tok in all_tokens:
            cand_id = _looks_like_msv_token(tok)
            if cand_id:
                msv = cand_id
                break

    # Build candidate segments for human name extraction
    candidates: list[str] = []
    # Also include stem stripped of MSV / leading index as a full candidate
    stem_no_msv = stem
    if msv:
        stem_no_msv = re.sub(rf"\b{re.escape(msv)}\b", " ", stem_no_msv)
    stem_no_msv = re.sub(r"^\s*\d{1,2}\s*[.)\-–_]+\s*", "", stem_no_msv).strip()
    if stem_no_msv:
        candidates.append(stem_no_msv.replace("_", " ").replace(".", " "))

    # Split on major delimiters (_, -, |, (), [], .)
    for seg in re.split(r"[-–—|()\[\].]+", stem):
        seg_clean = seg.strip()
        if not seg_clean:
            continue
        # Join underscore runs as spaces too: e.g. Tran_Thi_Mai -> Tran Thi Mai
        candidates.append(seg_clean.replace("_", " "))
        for sub in seg_clean.split("_"):
            if sub.strip():
                candidates.append(sub.strip())

    best_name = ""
    best_score = 0
    for seg in candidates:
        cleaned = _clean_candidate_name(seg)
        if not cleaned or not is_plausible_person_name(cleaned):
            continue
        sc = _score_vn_name(cleaned)
        if sc > best_score:
            best_score = sc
            best_name = _normalize_person_name_case(cleaned)

    # Require minimum confidence so pure topic filenames like "ChiPheo_AI_Suspect" don't false-trigger
    if best_score < 4:
        best_name = ""

    return {
        "ho_ten": best_name,
        "msv": msv,
        "chuyen_nganh": chuyen_nganh,
        "dob": dob,
    }


def _scan_lines_for_metadata(lines: list[str]) -> dict[str, str]:
    ho_ten = ""
    msv = ""
    chuyen_nganh = ""
    lop_fallback = ""
    dob = ""

    name_patterns = [
        r"(?:Họ\s*(?:và|&)?\s*tên(?:\s*(?:sinh\s*viên|học\s*viên|SV|HV))?|Sinh\s*viên(?:\s*thực\s*hiện)?|Học\s*viên(?:\s*thực\s*hiện)?|SVTH|HVTH|Người\s*thực\s*hiện|Tác\s*giả)\s*[:\-–]\s*([^\n|]{2,75})",
    ]
    msv_patterns = [
        r"(?:MSSV|MSV|MSHV|Mã\s*(?:số\s*)?(?:sinh\s*viên|học\s*viên)|Mã\s*SV|Mã\s*HV|Student\s*ID)\s*[:\-–]?\s*([A-Za-z0-9\-_.]{4,24})",
    ]
    major_patterns = [
        r"(?:Chuyên\s*ngành|(?:Khóa|Khoá)\s*/\s*Ng[h]?ành(?:\s*đào\s*tạo)?|Ng[h]?ành(?:\s*học|\s*đào\s*tạo)?(?:\s*/\s*(?:khóa|khoá))?|Khoa)\s*[:\-–]\s*([^\n|]{2,85})",
    ]
    lop_patterns = [
        r"(?:Lớp(?:\s*hành\s*chính)?|Khóa|Khoá)\s*[:\-–]\s*([^\n|]{2,65})",
    ]
    dob_patterns = [
        r"(?:Ngày\s*sinh|Năm\s*sinh|DOB|Date\s*of\s*birth|Sinh\s*ngày)\s*[:\-–]\s*([0-9]{1,2}[\/\-\.][0-9]{1,2}[\/\-\.][0-9]{2,4}|ngày\s*\d{1,2}\s*tháng\s*\d{1,2}\s*năm\s*\d{4}|[0-9]{4})",
    ]

    for raw_line in lines:
        line = _repair_pdf_spaced_vietnamese(raw_line)
        is_instructor_line = bool(_INSTRUCTOR_LINE_RE.search(line))
        for seg in [s.strip() for s in line.split("|") if s.strip()]:
            if not ho_ten and not is_instructor_line and not _INSTRUCTOR_LINE_RE.search(seg):
                for pat in name_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        candidate = _clean_field(m.group(1))
                        # Extract MSV if appended to same line, e.g. "Trần Thị A - 23010244" or "23010244 - Trần Thị A"
                        if not msv:
                            for tok in re.split(r"[\s\-–,;()]+", candidate):
                                msv_inline = _looks_like_msv_token(tok)
                                if msv_inline:
                                    msv = msv_inline
                                    candidate = candidate.replace(tok, " ")
                                    break
                        candidate = re.split(
                            r"(?:MSSV|MSV|MSHV|Mã\s*(?:số\s*)?(?:SV|HV|sinh\s*viên)|Ngày\s*sinh|DOB|Chuyên\s*ngành|Ngành|Lớp)\b",
                            candidate,
                            maxsplit=1,
                            flags=re.IGNORECASE,
                        )[0]
                        cleaned_name = _split_camel_case(_repair_pdf_spaced_vietnamese(_clean_field(candidate)))
                        cleaned_name = re.sub(r"\s{2,}", " ", cleaned_name).strip()
                        if is_plausible_person_name(cleaned_name):
                            ho_ten = cleaned_name
                        break

            if not msv:
                for pat in msv_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        msv_cand = _clean_field(m.group(1)).upper()
                        # Take first alphanumeric token in case rest of line leaked
                        first_tok = msv_cand.split()[0] if msv_cand else ""
                        if first_tok and len(first_tok) >= 4:
                            msv = first_tok
                        break

            if not chuyen_nganh:
                for pat in major_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        candidate = _clean_field(m.group(1))
                        candidate = re.split(r"(?:Ngày\s*sinh|DOB|MSSV|MSV|Giảng\s*viên)\b", candidate, maxsplit=1, flags=re.IGNORECASE)[0]
                        cand_major = _clean_major_field(candidate)
                        if cand_major and not re.fullmatch(r"TMT\s*\d+", cand_major, flags=re.IGNORECASE):
                            chuyen_nganh = cand_major
                        break

            if not chuyen_nganh and not lop_fallback:
                for pat in lop_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        candidate = _clean_field(m.group(1))
                        candidate = re.split(r"(?:Ngày\s*sinh|DOB|MSSV|MSV|Giảng\s*viên)\b", candidate, maxsplit=1, flags=re.IGNORECASE)[0]
                        cand_lop = _clean_major_field(candidate)
                        if cand_lop and not re.fullmatch(r"TMT\s*\d+", cand_lop, flags=re.IGNORECASE):
                            lop_fallback = cand_lop
                        break

            if not dob:
                for pat in dob_patterns:
                    m = re.search(pat, seg, flags=re.IGNORECASE)
                    if m:
                        dob = _clean_field(m.group(1))
                        break

    return {
        "ho_ten": ho_ten,
        "msv": msv,
        "chuyen_nganh": chuyen_nganh or lop_fallback,
        "dob": dob,
    }


def extract_student_metadata(text: str, filename: str = "") -> dict[str, Any]:
    raw_text = unicodedata.normalize("NFC", text or "")
    head = raw_text[:4800]
    head_lines = [ln.strip() for ln in head.splitlines() if ln.strip()]
    merged_head = _merge_split_label_lines(head_lines)
    doc_meta = _scan_lines_for_metadata(merged_head[:65])

    if (not doc_meta["ho_ten"] or not doc_meta["msv"]) and len(raw_text) > 4800:
        tail = raw_text[-900:]
        tail_lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
        tail_meta = _scan_lines_for_metadata(_merge_split_label_lines(tail_lines))
        for k in ("ho_ten", "msv", "chuyen_nganh", "dob"):
            if not doc_meta[k] and tail_meta[k]:
                doc_meta[k] = tail_meta[k]

    file_meta = _extract_metadata_from_filename(filename)

    ho_ten = doc_meta["ho_ten"]
    if not ho_ten or not is_plausible_person_name(ho_ten):
        if file_meta["ho_ten"]:
            ho_ten = file_meta["ho_ten"]
    ho_ten = _normalize_person_name_case(ho_ten) if ho_ten else ""

    msv = doc_meta["msv"] or file_meta["msv"]
    chuyen_nganh = doc_meta["chuyen_nganh"] or file_meta["chuyen_nganh"]
    dob = doc_meta["dob"] or file_meta["dob"]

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
