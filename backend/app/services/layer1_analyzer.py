from __future__ import annotations

import math
import re
from typing import Any

_ABBREV_PATTERNS = [
    r"\bTP\.", r"\bTS\.", r"\bThS\.", r"\bPGS\.", r"\bGS\.",
    r"\bCN\.", r"\bNXB\.", r"\bVD\.", r"\btr\.", r"\bSt\.",
    r"\bv\.v\.", r"\bMr\.", r"\bMrs\.", r"\bDr\.",
]

AI_CLICHE_PATTERNS: list[tuple[str, str]] = [
    (r"không chỉ\b[^.!?\n]{2,110}\bmà còn\b", "không chỉ ... mà còn ..."),
    (r"không phải\b[^.!?\n]{2,90}\bmà là\b", "không phải ... mà là ..."),
    (r"\btừ đó cho thấy\b", "từ đó cho thấy"),
    (r"\bqua đó khẳng định\b", "qua đó khẳng định"),
    (r"\bđiều này cho thấy\b", "điều này cho thấy"),
    (r"\btrong bối cảnh hiện nay\b", "trong bối cảnh hiện nay"),
    (r"\bđóng vai trò như một\b", "đóng vai trò như một"),
    (r"\bđóng một vai trò quan trọng\b", "đóng một vai trò quan trọng"),
    (r"\bvẽ nên một bức tranh\b", "vẽ nên một bức tranh"),
    (r"\bdệt nên\b", "dệt nên"),
    (r"\bminh chứng hùng hồn\b", "minh chứng hùng hồn"),
    (r"\bnhững cung bậc cảm xúc\b", "những cung bậc cảm xúc"),
    (r"\btổng hòa các yếu tố\b", "tổng hòa các yếu tố"),
    (r"\bnhiều nhà nghiên cứu cho rằng\b", "nhiều nhà nghiên cứu cho rằng"),
    (r"\btóm lại,\s", "tóm lại,"),
    (r"\bnhìn chung,\s", "nhìn chung,"),
    (r"\bchính vì vậy,\s", "chính vì vậy,"),
    (r"\bkhía cạnh đa chiều\b", "khía cạnh đa chiều"),
    (r"\bmột bản giao hưởng\b", "một bản giao hưởng"),
    (r"\bchạm đến trái tim\b", "chạm đến trái tim"),
    (r"\bsợi chỉ đỏ xuyên suốt\b", "sợi chỉ đỏ xuyên suốt"),
    (r"\btầm vóc vượt thời đại\b", "tầm vóc vượt thời đại"),
    (r"\bgiá trị nhân văn sâu sắc\b", "giá trị nhân văn sâu sắc"),
]

_COVER_LINE_RE = re.compile(
    r"^(?:Họ\s*(?:và|&)?\s*tên|Sinh\s*viên|Học\s*viên|SVTH|HVTH|MSSV|MSV|Mã\s*(?:số\s*)?(?:sinh\s*viên|học\s*viên)|Chuyên\s*ngành|Ngành|Khoa|Lớp|Ngày\s*sinh|Năm\s*sinh|DOB|Đề\s*tài|Bài\s*tiểu\s*luận|Trường\s*Đại\s*học|Môn\s*học|Học\s*phần|Giảng\s*viên)\b",
    flags=re.IGNORECASE,
)


def strip_cover_metadata_lines(text: str) -> str:
    lines = (text or "").splitlines()
    body_lines: list[str] = []
    in_header_zone = True
    for idx, line in enumerate(lines):
        s = line.strip()
        if not s:
            if not in_header_zone:
                body_lines.append("")
            continue
        if in_header_zone and idx < 22 and (_COVER_LINE_RE.match(s) or ("|" in s and len(s) < 95)):
            continue
        if len(s.split()) >= 12:
            in_header_zone = False
        body_lines.append(s)
    stripped = "\n".join(body_lines).strip()
    return stripped if len(stripped.split()) >= 40 else (text or "").strip()


def split_vietnamese_sentences(text: str) -> list[str]:
    if not text:
        return []
    protected = text
    protected = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", protected)
    protected = re.sub(r"(^|\n)\s*(\d{1,2})\.\s+", r"\1\2<DOT> ", protected)
    for pat in _ABBREV_PATTERNS:
        protected = re.sub(pat, lambda m: m.group(0).replace(".", "<DOT>"), protected)
    protected = re.sub(r"\b([A-ZÀ-Ỹ])\.", r"\1<DOT>", protected)

    raw_chunks = re.split(r"(?<=[.!?…])\s+|\n{2,}", protected)
    sentences: list[str] = []
    for chunk in raw_chunks:
        restored = chunk.replace("<DOT>", ".").strip()
        visible = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]", "", restored).strip()
        words = re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*|\d+(?:[.,]\d+)?", visible, flags=re.UNICODE)
        if len(words) >= 3:
            sentences.append(visible)
    return sentences


def count_words(text: str) -> int:
    visible = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]", "", text or "")
    return len(re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*|\d+(?:[.,]\d+)?", visible, flags=re.UNICODE))


def analyze_layer1(text: str, font_anomalies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    raw_text = text or ""
    body_text = strip_cover_metadata_lines(raw_text)
    sentences = split_vietnamese_sentences(body_text)
    word_count = count_words(body_text)
    sentence_count = len(sentences)

    lengths = [count_words(s) for s in sentences]
    if lengths:
        avg_len = sum(lengths) / len(lengths)
        variance = sum((x - avg_len) ** 2 for x in lengths) / len(lengths)
        burstiness_std = math.sqrt(variance)
        burstiness_cv = (burstiness_std / avg_len) if avg_len > 0 else 0.0
        short_ratio = sum(1 for x in lengths if x <= 10) / len(lengths)
        long_ratio = sum(1 for x in lengths if x >= 30) / len(lengths)
    else:
        avg_len = 0.0
        burstiness_std = 0.0
        burstiness_cv = 0.0
        short_ratio = 0.0
        long_ratio = 0.0

    em_dash_count = raw_text.count("—")
    en_dash_count = raw_text.count("–")
    curly_quote_count = sum(raw_text.count(ch) for ch in ("“", "”", "‘", "’"))
    straight_quote_count = raw_text.count('"') + raw_text.count("'")
    zero_width_count = sum(raw_text.count(ch) for ch in ("\u200b", "\u200c", "\u200d", "\u2060", "\u00ad", "\ufeff"))
    nbsp_count = raw_text.count("\u00a0")
    markdown_artifact_count = len(re.findall(r"\*\*[^*\n]{2,80}\*\*", raw_text)) + len(
        re.findall(r"^#{1,4}\s+", raw_text, flags=re.MULTILINE)
    )

    quote_mix_anomaly = curly_quote_count >= 4 and straight_quote_count >= 2
    em_dash_per_1k = (em_dash_count / max(word_count, 1)) * 1000.0
    punctuation_ratio = ((em_dash_count + zero_width_count + markdown_artifact_count) / max(sentence_count, 1)) * 100.0

    font_anomalies = font_anomalies or []
    font_anomaly_count = len(font_anomalies)

    cliche_hits: list[dict[str, Any]] = []
    cliche_total_count = 0
    for pattern, label in AI_CLICHE_PATTERNS:
        matches = list(re.finditer(pattern, body_text, flags=re.IGNORECASE))
        if matches:
            cliche_total_count += len(matches)
            cliche_hits.append(
                {
                    "pattern": label,
                    "count": len(matches),
                    "examples": [m.group(0).strip()[:90] for m in matches[:3]],
                }
            )
    cliche_per_1k = (cliche_total_count / max(word_count, 1)) * 1000.0

    risk = 0
    signals: list[str] = []

    if sentence_count >= 6:
        if burstiness_cv < 0.28 or burstiness_std < 4.5:
            risk += 26
            signals.append(
                f"Độ biến thiên độ dài câu rất đều (Burstiness SD = {burstiness_std:.1f}, CV = {burstiness_cv:.2f}), ít câu ngắn/dài đan xen tự nhiên."
            )
        elif burstiness_cv < 0.38 or burstiness_std < 6.0:
            risk += 14
            signals.append(
                f"Độ dài câu khá đồng đều (Burstiness SD = {burstiness_std:.1f}, CV = {burstiness_cv:.2f})."
            )

    if em_dash_count >= 3 or em_dash_per_1k >= 6.0:
        risk += 20
        signals.append(f"Mật độ dấu gạch ngang dài (—) cao bất thường: {em_dash_count} lần ({em_dash_per_1k:.1f}/1.000 từ).")
    elif em_dash_count >= 1:
        risk += 8
        signals.append(f"Xuất hiện {em_dash_count} dấu gạch ngang dài (—) thường gặp khi copy từ LLM.")

    if zero_width_count > 0:
        risk += 22
        signals.append(f"Phát hiện {zero_width_count} ký tự ẩn (zero-width space / soft hyphen) trong văn bản.")

    if font_anomaly_count > 0:
        risk += min(24, 12 + font_anomaly_count * 4)
        signals.append(f"Phát hiện {font_anomaly_count} đoạn thay đổi phông/cỡ chữ đột ngột (dấu hiệu dán từ nguồn ngoài).")

    if quote_mix_anomaly:
        risk += 8
        signals.append(f"Lẫn lộn dấu ngoặc kép cong ({curly_quote_count}) và thẳng ({straight_quote_count}).")

    if markdown_artifact_count > 0:
        risk += 15
        signals.append(f"Còn sót {markdown_artifact_count} ký hiệu định dạng Markdown (** hoặc ###).")

    if cliche_total_count >= 5 or cliche_per_1k >= 10.0:
        risk += 24
        signals.append(f"Mật độ cụm từ sáo mòn kiểu AI tiếng Việt cao: {cliche_total_count} lần ({cliche_per_1k:.1f}/1.000 từ).")
    elif cliche_total_count >= 2:
        risk += 10
        signals.append(f"Có {cliche_total_count} cụm cấu trúc quen thuộc của AI tiếng Việt.")

    return {
        "word_count": word_count,
        "sentence_count": sentence_count,
        "avg_sentence_len": round(avg_len, 2),
        "burstiness_std": round(burstiness_std, 2),
        "burstiness_cv": round(burstiness_cv, 3),
        "short_sentence_ratio": round(short_ratio, 3),
        "long_sentence_ratio": round(long_ratio, 3),
        "punctuation_ratio": round(punctuation_ratio, 2),
        "em_dash_count": em_dash_count,
        "en_dash_count": en_dash_count,
        "em_dash_per_1k_words": round(em_dash_per_1k, 2),
        "curly_quote_count": curly_quote_count,
        "straight_quote_count": straight_quote_count,
        "quote_mix_anomaly": quote_mix_anomaly,
        "zero_width_count": zero_width_count,
        "nbsp_count": nbsp_count,
        "markdown_artifact_count": markdown_artifact_count,
        "font_anomaly_count": font_anomaly_count,
        "font_anomalies": font_anomalies[:10],
        "cliche_total_count": cliche_total_count,
        "cliche_per_1k_words": round(cliche_per_1k, 2),
        "cliche_hits": cliche_hits,
        "layer1_risk_score": min(100, risk),
        "signals": signals,
    }
