from __future__ import annotations

import json
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Generator

from app.config import DB_DIR, DEFAULT_DB_PATH, get_default_settings

_ACTIVE_DB_TARGET: str = str(DEFAULT_DB_PATH)
_MEMORY_ANCHORS: dict[str, sqlite3.Connection] = {}

DEFAULT_MEMORY_RULES = [
    (
        "Ưu tiên trừ nặng lỗi bịa trích dẫn thơ/văn hoặc gán sai quan điểm cho nhà nghiên cứu, nhà lý luận phê bình.",
        "trich_dan",
    ),
    (
        "Khuyến khích góc nhìn phản biện cá nhân, cảm thụ thẩm mỹ tinh tế và dám chọn lập trường rõ ràng.",
        "cham_diem",
    ),
    (
        "Không trừ điểm nếu sinh viên diễn đạt mộc mạc nhưng lập luận sắc bén; phân biệt rõ văn mẫu truyền thống với văn do AI tạo.",
        "check_ai",
    ),
]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def normalize_name(name: str) -> str:
    if not name:
        return ""
    cleaned = " ".join(name.strip().split()).lower()
    return unicodedata.normalize("NFKC", cleaned)


def _is_uri_or_memory(target: str) -> bool:
    return target == ":memory:" or target.startswith("file:")


def set_db_path(db_target: str | Path) -> None:
    global _ACTIVE_DB_TARGET
    _ACTIVE_DB_TARGET = str(db_target)


def get_db_path() -> str:
    return _ACTIVE_DB_TARGET


def _open_connection(db_target: str | None = None) -> sqlite3.Connection:
    target = str(db_target or _ACTIVE_DB_TARGET)
    is_uri = target.startswith("file:")
    if not _is_uri_or_memory(target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, uri=is_uri, check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    if not _is_uri_or_memory(target):
        conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def get_conn(db_target: str | None = None) -> Generator[sqlite3.Connection, None, None]:
    conn = _open_connection(db_target)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_target: str | None = None) -> None:
    target = str(db_target or _ACTIVE_DB_TARGET)
    if target.startswith("file:") and "mode=memory" in target and target not in _MEMORY_ANCHORS:
        _MEMORY_ANCHORS[target] = _open_connection(target)

    if not _is_uri_or_memory(target):
        DB_DIR.mkdir(parents=True, exist_ok=True)

    with get_conn(target) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                msv TEXT PRIMARY KEY,
                ho_ten TEXT NOT NULL DEFAULT '',
                chuyen_nganh TEXT DEFAULT '',
                dob TEXT DEFAULT '',
                muc_do_chu_y TEXT NOT NULL DEFAULT 'binh_thuong',
                ghi_chu_giang_vien TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tieu_de TEXT NOT NULL,
                cap_hoc TEXT NOT NULL DEFAULT 'cu_nhan',
                de_bai TEXT NOT NULL DEFAULT '',
                yeu_cau_va_rubric TEXT NOT NULL DEFAULT '',
                thang_diem REAL NOT NULL DEFAULT 10.0,
                buoc_lam_tron REAL NOT NULL DEFAULT 0.25,
                sample_ids_json TEXT DEFAULT '[]',
                ngay_tao TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assignment_id INTEGER NOT NULL REFERENCES assignments(id),
                msv TEXT REFERENCES students(msv),
                extracted_ho_ten TEXT DEFAULT '',
                extracted_msv TEXT DEFAULT '',
                extracted_chuyen_nganh TEXT DEFAULT '',
                extracted_dob TEXT DEFAULT '',
                metadata_missing INTEGER NOT NULL DEFAULT 0,
                source_type TEXT DEFAULT 'docx',
                source_name TEXT DEFAULT '',
                raw_text TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT DEFAULT '',
                word_count INTEGER DEFAULT 0,
                sentence_count INTEGER DEFAULT 0,
                avg_sentence_len REAL DEFAULT 0.0,
                burstiness_std REAL DEFAULT 0.0,
                punctuation_ratio REAL DEFAULT 0.0,
                layer1_metrics_json TEXT DEFAULT '{}',
                anomaly_flag INTEGER NOT NULL DEFAULT 0,
                anomaly_reason TEXT DEFAULT '',
                strict_mode_used INTEGER NOT NULL DEFAULT 0,
                brain_used TEXT DEFAULT '',
                model_used TEXT DEFAULT '',
                diem_de_xuat REAL,
                diem_so REAL,
                rubric_breakdown_json TEXT DEFAULT '[]',
                common_errors_json TEXT DEFAULT '[]',
                nhan_xet_chi_tiet TEXT DEFAULT '',
                citation_checks_json TEXT DEFAULT '[]',
                ai_risk_level TEXT DEFAULT 'Chưa chấm',
                ai_flagged_passages_json TEXT DEFAULT '[]',
                ai_summary TEXT DEFAULT '',
                oral_questions_json TEXT DEFAULT '[]',
                grounding_sources_json TEXT DEFAULT '[]',
                marked INTEGER NOT NULL DEFAULT 0,
                marked_note TEXT DEFAULT '',
                ghi_chu_bai_lam TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS sample_essays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tieu_de TEXT NOT NULL,
                cap_hoc TEXT NOT NULL DEFAULT 'cu_nhan',
                diem_so REAL NOT NULL,
                noi_dung TEXT NOT NULL,
                nhan_xet_cua_giang_vien TEXT DEFAULT '',
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS instructor_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                noi_dung TEXT NOT NULL,
                nhom TEXT DEFAULT 'chung',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS nestor_chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES submissions(id),
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                brain_used TEXT DEFAULT '',
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM instructor_memory").fetchone()[0]
        if count == 0:
            ts = now_iso()
            for rule_text, group in DEFAULT_MEMORY_RULES:
                conn.execute(
                    "INSERT INTO instructor_memory (noi_dung, nhom, is_active, created_at) VALUES (?, ?, 1, ?)",
                    (rule_text, group, ts),
                )

        defaults = get_default_settings()
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (k, str(v)),
            )


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _safe_json_loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


# ---------------- Settings ----------------

def load_settings(conn: sqlite3.Connection) -> dict[str, str]:
    defaults = get_default_settings()
    rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    result = dict(defaults)
    for row in rows:
        result[row["key"]] = row["value"]
    if not result.get("gemini_api_key") and defaults.get("gemini_api_key"):
        result["gemini_api_key"] = defaults["gemini_api_key"]
    if not result.get("openai_api_key") and defaults.get("openai_api_key"):
        result["openai_api_key"] = defaults["openai_api_key"]
    return result


def save_settings(conn: sqlite3.Connection, updates: dict[str, Any]) -> dict[str, str]:
    for key, value in updates.items():
        if value is None:
            continue
        str_val = "true" if value is True else ("false" if value is False else str(value))
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str_val),
        )
    return load_settings(conn)


# ---------------- Students ----------------

def upsert_student(
    conn: sqlite3.Connection,
    msv: str,
    ho_ten: str = "",
    chuyen_nganh: str = "",
    dob: str = "",
    muc_do_chu_y: str | None = None,
    ghi_chu_giang_vien: str | None = None,
) -> dict[str, Any] | None:
    clean_msv = (msv or "").strip()
    if not clean_msv:
        return None
    ts = now_iso()
    existing = conn.execute("SELECT * FROM students WHERE msv = ?", (clean_msv,)).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO students (msv, ho_ten, chuyen_nganh, dob, muc_do_chu_y, ghi_chu_giang_vien, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_msv,
                (ho_ten or "").strip(),
                (chuyen_nganh or "").strip(),
                (dob or "").strip(),
                muc_do_chu_y or "binh_thuong",
                ghi_chu_giang_vien or "",
                ts,
                ts,
            ),
        )
    else:
        new_ho_ten = (ho_ten or "").strip() or existing["ho_ten"]
        new_chuyen_nganh = (chuyen_nganh or "").strip() or existing["chuyen_nganh"]
        new_dob = (dob or "").strip() or existing["dob"]
        new_muc_do = muc_do_chu_y if muc_do_chu_y is not None else existing["muc_do_chu_y"]
        new_ghi_chu = ghi_chu_giang_vien if ghi_chu_giang_vien is not None else existing["ghi_chu_giang_vien"]
        conn.execute(
            """
            UPDATE students
            SET ho_ten = ?, chuyen_nganh = ?, dob = ?, muc_do_chu_y = ?, ghi_chu_giang_vien = ?, updated_at = ?
            WHERE msv = ?
            """,
            (new_ho_ten, new_chuyen_nganh, new_dob, new_muc_do, new_ghi_chu, ts, clean_msv),
        )
    return _row_to_dict(conn.execute("SELECT * FROM students WHERE msv = ?", (clean_msv,)).fetchone())


def get_student(conn: sqlite3.Connection, msv: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM students WHERE msv = ?", (msv.strip(),)).fetchone()
    return _row_to_dict(row)


def find_student_by_name(conn: sqlite3.Connection, ho_ten: str) -> dict[str, Any] | None:
    target = normalize_name(ho_ten)
    if not target:
        return None
    rows = conn.execute("SELECT * FROM students").fetchall()
    for row in rows:
        if normalize_name(row["ho_ten"]) == target:
            return dict(row)
    return None


def list_students(conn: sqlite3.Connection, search: str = "", attention_only: bool = False) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT s.*,
               COUNT(sub.id) AS submission_count,
               AVG(CASE WHEN sub.diem_so IS NOT NULL THEN sub.diem_so END) AS avg_score,
               MAX(sub.anomaly_flag) AS has_anomaly,
               SUM(CASE WHEN sub.marked = 1 THEN 1 ELSE 0 END) AS marked_count
        FROM students s
        LEFT JOIN submissions sub ON sub.msv = s.msv
        GROUP BY s.msv
        ORDER BY CASE WHEN s.muc_do_chu_y = 'can_theo_doi_ky' THEN 0 ELSE 1 END, s.updated_at DESC
        """
    ).fetchall()
    result = []
    q = normalize_name(search)
    for r in rows:
        item = dict(r)
        if attention_only and item["muc_do_chu_y"] != "can_theo_doi_ky":
            continue
        if q:
            hay = f"{item['msv']} {item['ho_ten']} {item['chuyen_nganh']}".lower()
            if q not in hay:
                continue
        result.append(item)
    return result


def get_prior_submissions_for_student(
    conn: sqlite3.Connection,
    msv: str = "",
    ho_ten: str = "",
    exclude_submission_id: int | None = None,
) -> list[dict[str, Any]]:
    clean_msv = (msv or "").strip()
    norm_ho_ten = normalize_name(ho_ten)
    rows = conn.execute(
        """
        SELECT sub.*, a.tieu_de AS assignment_title, a.cap_hoc, a.thang_diem
        FROM submissions sub
        JOIN assignments a ON a.id = sub.assignment_id
        WHERE sub.status = 'completed'
        ORDER BY sub.created_at ASC, sub.id ASC
        """
    ).fetchall()
    matched = []
    for row in rows:
        if exclude_submission_id is not None and row["id"] == exclude_submission_id:
            continue
        row_msv = (row["msv"] or row["extracted_msv"] or "").strip()
        row_name = normalize_name(row["extracted_ho_ten"] or "")
        if clean_msv and row_msv and row_msv == clean_msv:
            matched.append(dict(row))
        elif norm_ho_ten and row_name and row_name == norm_ho_ten:
            matched.append(dict(row))
    return matched


# ---------------- Assignments ----------------

def parse_assignment_row(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["sample_ids"] = _safe_json_loads(d.get("sample_ids_json"), [])
    return d


def create_assignment(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    cur = conn.execute(
        """
        INSERT INTO assignments (tieu_de, cap_hoc, de_bai, yeu_cau_va_rubric, thang_diem, buoc_lam_tron, sample_ids_json, ngay_tao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["tieu_de"].strip(),
            data.get("cap_hoc", "cu_nhan"),
            data.get("de_bai", ""),
            data.get("yeu_cau_va_rubric", ""),
            float(data.get("thang_diem", 10.0)),
            float(data.get("buoc_lam_tron", 0.25)),
            json.dumps(data.get("sample_ids", []), ensure_ascii=False),
            ts,
        ),
    )
    row = conn.execute("SELECT * FROM assignments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return parse_assignment_row(row)  # type: ignore[return-value]


def get_assignment(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
    return parse_assignment_row(row)


def list_assignments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT a.*,
               COUNT(s.id) AS total_submissions,
               SUM(CASE WHEN s.status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
               SUM(CASE WHEN s.status = 'error' THEN 1 ELSE 0 END) AS error_count,
               SUM(CASE WHEN s.marked = 1 THEN 1 ELSE 0 END) AS marked_count
        FROM assignments a
        LEFT JOIN submissions s ON s.assignment_id = a.id
        GROUP BY a.id
        ORDER BY a.id DESC
        """
    ).fetchall()
    return [parse_assignment_row(r) for r in rows if r is not None]


def update_assignment(conn: sqlite3.Connection, assignment_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
    existing = get_assignment(conn, assignment_id)
    if existing is None:
        return None
    merged = {
        "tieu_de": updates.get("tieu_de", existing["tieu_de"]),
        "cap_hoc": updates.get("cap_hoc", existing["cap_hoc"]),
        "de_bai": updates.get("de_bai", existing["de_bai"]),
        "yeu_cau_va_rubric": updates.get("yeu_cau_va_rubric", existing["yeu_cau_va_rubric"]),
        "thang_diem": float(updates.get("thang_diem", existing["thang_diem"])),
        "buoc_lam_tron": float(updates.get("buoc_lam_tron", existing["buoc_lam_tron"])),
        "sample_ids": updates.get("sample_ids", existing["sample_ids"]),
    }
    conn.execute(
        """
        UPDATE assignments
        SET tieu_de = ?, cap_hoc = ?, de_bai = ?, yeu_cau_va_rubric = ?, thang_diem = ?, buoc_lam_tron = ?, sample_ids_json = ?
        WHERE id = ?
        """,
        (
            merged["tieu_de"],
            merged["cap_hoc"],
            merged["de_bai"],
            merged["yeu_cau_va_rubric"],
            merged["thang_diem"],
            merged["buoc_lam_tron"],
            json.dumps(merged["sample_ids"], ensure_ascii=False),
            assignment_id,
        ),
    )
    return get_assignment(conn, assignment_id)


# ---------------- Submissions ----------------

def parse_submission_row(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["layer1_metrics"] = _safe_json_loads(d.get("layer1_metrics_json"), {})
    d["rubric_breakdown"] = _safe_json_loads(d.get("rubric_breakdown_json"), [])
    d["common_errors"] = _safe_json_loads(d.get("common_errors_json"), [])
    d["citation_checks"] = _safe_json_loads(d.get("citation_checks_json"), [])
    d["ai_flagged_passages"] = _safe_json_loads(d.get("ai_flagged_passages_json"), [])
    d["oral_questions"] = _safe_json_loads(d.get("oral_questions_json"), [])
    d["grounding_sources"] = _safe_json_loads(d.get("grounding_sources_json"), [])
    return d


def create_submission(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    msv = (payload.get("msv") or payload.get("extracted_msv") or "").strip() or None
    if msv:
        upsert_student(
            conn,
            msv=msv,
            ho_ten=payload.get("extracted_ho_ten", ""),
            chuyen_nganh=payload.get("extracted_chuyen_nganh", ""),
            dob=payload.get("extracted_dob", ""),
        )
    cur = conn.execute(
        """
        INSERT INTO submissions (
            assignment_id, msv, extracted_ho_ten, extracted_msv, extracted_chuyen_nganh, extracted_dob,
            metadata_missing, source_type, source_name, raw_text, status, error_message,
            word_count, sentence_count, avg_sentence_len, burstiness_std, punctuation_ratio,
            layer1_metrics_json, anomaly_flag, anomaly_reason, strict_mode_used,
            marked, marked_note, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload["assignment_id"],
            msv,
            payload.get("extracted_ho_ten", ""),
            payload.get("extracted_msv", ""),
            payload.get("extracted_chuyen_nganh", ""),
            payload.get("extracted_dob", ""),
            1 if payload.get("metadata_missing") else 0,
            payload.get("source_type", "docx"),
            payload.get("source_name", ""),
            payload.get("raw_text", ""),
            payload.get("status", "pending"),
            payload.get("error_message", ""),
            int(payload.get("word_count", 0)),
            int(payload.get("sentence_count", 0)),
            float(payload.get("avg_sentence_len", 0.0)),
            float(payload.get("burstiness_std", 0.0)),
            float(payload.get("punctuation_ratio", 0.0)),
            json.dumps(payload.get("layer1_metrics", {}), ensure_ascii=False),
            1 if payload.get("anomaly_flag") else 0,
            payload.get("anomaly_reason", ""),
            1 if payload.get("strict_mode_used") else 0,
            1 if payload.get("marked") else 0,
            payload.get("marked_note", ""),
            ts,
            ts,
        ),
    )
    return get_submission(conn, cur.lastrowid)  # type: ignore[return-value]


def get_submission(conn: sqlite3.Connection, submission_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT sub.*,
               st.muc_do_chu_y AS student_muc_do_chu_y,
               st.ghi_chu_giang_vien AS student_ghi_chu_giang_vien,
               a.tieu_de AS assignment_title,
               a.cap_hoc AS assignment_cap_hoc,
               a.thang_diem AS assignment_thang_diem
        FROM submissions sub
        LEFT JOIN students st ON st.msv = sub.msv
        LEFT JOIN assignments a ON a.id = sub.assignment_id
        WHERE sub.id = ?
        """,
        (submission_id,),
    ).fetchone()
    return parse_submission_row(row)


def list_submissions_for_assignment(conn: sqlite3.Connection, assignment_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT sub.*,
               st.muc_do_chu_y AS student_muc_do_chu_y,
               st.ghi_chu_giang_vien AS student_ghi_chu_giang_vien
        FROM submissions sub
        LEFT JOIN students st ON st.msv = sub.msv
        WHERE sub.assignment_id = ?
        ORDER BY sub.id ASC
        """,
        (assignment_id,),
    ).fetchall()
    return [parse_submission_row(r) for r in rows if r is not None]


def update_submission_fields(conn: sqlite3.Connection, submission_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    if not fields:
        return get_submission(conn, submission_id)
    json_map = {
        "layer1_metrics": "layer1_metrics_json",
        "rubric_breakdown": "rubric_breakdown_json",
        "common_errors": "common_errors_json",
        "citation_checks": "citation_checks_json",
        "ai_flagged_passages": "ai_flagged_passages_json",
        "oral_questions": "oral_questions_json",
        "grounding_sources": "grounding_sources_json",
    }
    cols = []
    vals: list[Any] = []
    for k, v in fields.items():
        if k in json_map:
            cols.append(f"{json_map[k]} = ?")
            vals.append(json.dumps(v, ensure_ascii=False))
        else:
            cols.append(f"{k} = ?")
            vals.append(v)
    cols.append("updated_at = ?")
    vals.append(now_iso())
    vals.append(submission_id)
    sql = f"UPDATE submissions SET {', '.join(cols)} WHERE id = ?"
    conn.execute(sql, tuple(vals))
    return get_submission(conn, submission_id)


# ---------------- Nestor Q&A Chats ----------------

def list_submission_chats(conn: sqlite3.Connection, submission_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM nestor_chats WHERE submission_id = ? ORDER BY id ASC",
        (submission_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def add_submission_chat(
    conn: sqlite3.Connection,
    submission_id: int,
    role: str,
    content: str,
    brain_used: str = "",
) -> dict[str, Any]:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO nestor_chats (submission_id, role, content, brain_used, created_at) VALUES (?, ?, ?, ?, ?)",
        (submission_id, role, content, brain_used, ts),
    )
    return dict(conn.execute("SELECT * FROM nestor_chats WHERE id = ?", (cur.lastrowid,)).fetchone())


# ---------------- Sample Essays ----------------

def list_sample_essays(conn: sqlite3.Connection, cap_hoc: str | None = None) -> list[dict[str, Any]]:
    if cap_hoc:
        rows = conn.execute(
            "SELECT * FROM sample_essays WHERE cap_hoc = ? ORDER BY id DESC", (cap_hoc,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM sample_essays ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def get_samples_by_ids(conn: sqlite3.Connection, sample_ids: list[int]) -> list[dict[str, Any]]:
    if not sample_ids:
        return []
    placeholders = ",".join("?" for _ in sample_ids)
    rows = conn.execute(
        f"SELECT * FROM sample_essays WHERE id IN ({placeholders}) ORDER BY id ASC",
        tuple(sample_ids),
    ).fetchall()
    return [dict(r) for r in rows]


def create_sample_essay(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    ts = now_iso()
    cur = conn.execute(
        """
        INSERT INTO sample_essays (tieu_de, cap_hoc, diem_so, noi_dung, nhan_xet_cua_giang_vien, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            data["tieu_de"].strip(),
            data.get("cap_hoc", "cu_nhan"),
            float(data["diem_so"]),
            data["noi_dung"],
            data.get("nhan_xet_cua_giang_vien", ""),
            ts,
        ),
    )
    return dict(conn.execute("SELECT * FROM sample_essays WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_sample_essay(conn: sqlite3.Connection, sample_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
    existing = conn.execute("SELECT * FROM sample_essays WHERE id = ?", (sample_id,)).fetchone()
    if existing is None:
        return None
    conn.execute(
        """
        UPDATE sample_essays
        SET tieu_de = ?, cap_hoc = ?, diem_so = ?, noi_dung = ?, nhan_xet_cua_giang_vien = ?
        WHERE id = ?
        """,
        (
            updates.get("tieu_de", existing["tieu_de"]),
            updates.get("cap_hoc", existing["cap_hoc"]),
            float(updates.get("diem_so", existing["diem_so"])),
            updates.get("noi_dung", existing["noi_dung"]),
            updates.get("nhan_xet_cua_giang_vien", existing["nhan_xet_cua_giang_vien"]),
            sample_id,
        ),
    )
    return dict(conn.execute("SELECT * FROM sample_essays WHERE id = ?", (sample_id,)).fetchone())


# ---------------- Instructor Memory ----------------

def list_memory_rules(conn: sqlite3.Connection, active_only: bool = False) -> list[dict[str, Any]]:
    if active_only:
        rows = conn.execute(
            "SELECT * FROM instructor_memory WHERE is_active = 1 ORDER BY id ASC"
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM instructor_memory ORDER BY is_active DESC, id DESC").fetchall()
    return [dict(r) for r in rows]


def create_memory_rule(conn: sqlite3.Connection, noi_dung: str, nhom: str = "chung") -> dict[str, Any]:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO instructor_memory (noi_dung, nhom, is_active, created_at) VALUES (?, ?, 1, ?)",
        (noi_dung.strip(), nhom or "chung", ts),
    )
    return dict(conn.execute("SELECT * FROM instructor_memory WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_memory_rule(conn: sqlite3.Connection, rule_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
    existing = conn.execute("SELECT * FROM instructor_memory WHERE id = ?", (rule_id,)).fetchone()
    if existing is None:
        return None
    conn.execute(
        "UPDATE instructor_memory SET noi_dung = ?, nhom = ?, is_active = ? WHERE id = ?",
        (
            updates.get("noi_dung", existing["noi_dung"]),
            updates.get("nhom", existing["nhom"]),
            int(updates.get("is_active", existing["is_active"])),
            rule_id,
        ),
    )
    return dict(conn.execute("SELECT * FROM instructor_memory WHERE id = ?", (rule_id,)).fetchone())


def toggle_memory_rule(conn: sqlite3.Connection, rule_id: int) -> dict[str, Any] | None:
    existing = conn.execute("SELECT * FROM instructor_memory WHERE id = ?", (rule_id,)).fetchone()
    if existing is None:
        return None
    new_state = 0 if existing["is_active"] else 1
    conn.execute("UPDATE instructor_memory SET is_active = ? WHERE id = ?", (new_state, rule_id))
    return dict(conn.execute("SELECT * FROM instructor_memory WHERE id = ?", (rule_id,)).fetchone())
