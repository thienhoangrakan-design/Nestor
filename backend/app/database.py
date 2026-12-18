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
            CREATE TABLE IF NOT EXISTS student_classes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ten_lop TEXT NOT NULL UNIQUE,
                mo_ta TEXT DEFAULT '',
                auto_created INTEGER NOT NULL DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS students (
                msv TEXT PRIMARY KEY,
                ho_ten TEXT NOT NULL DEFAULT '',
                chuyen_nganh TEXT DEFAULT '',
                lop_hoc TEXT DEFAULT '',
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
                lop_hoc TEXT DEFAULT '',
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
                diem_manh_json TEXT DEFAULT '[]',
                diem_can_cai_thien_json TEXT DEFAULT '[]',
                goi_y_sua_bai_json TEXT DEFAULT '[]',
                nhan_xet_chi_tiet TEXT DEFAULT '',
                nhan_xet_gui_sinh_vien TEXT DEFAULT '',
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

        # Safe column migrations for existing databases
        sub_cols = {row["name"] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
        migrations = [
            ("diem_manh_json", "TEXT DEFAULT '[]'"),
            ("diem_can_cai_thien_json", "TEXT DEFAULT '[]'"),
            ("goi_y_sua_bai_json", "TEXT DEFAULT '[]'"),
            ("nhan_xet_gui_sinh_vien", "TEXT DEFAULT ''"),
        ]
        for col_name, col_def in migrations:
            if col_name not in sub_cols:
                conn.execute(f"ALTER TABLE submissions ADD COLUMN {col_name} {col_def}")

        st_cols = {row["name"] for row in conn.execute("PRAGMA table_info(students)").fetchall()}
        if "lop_hoc" not in st_cols:
            conn.execute("ALTER TABLE students ADD COLUMN lop_hoc TEXT DEFAULT ''")

        asg_cols = {row["name"] for row in conn.execute("PRAGMA table_info(assignments)").fetchall()}
        if "lop_hoc" not in asg_cols:
            conn.execute("ALTER TABLE assignments ADD COLUMN lop_hoc TEXT DEFAULT ''")

        # Auto-migrate deprecated Gemini model names in existing app_settings
        deprecated_default = {"gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-flash-8b"}
        deprecated_strong = {"gemini-2.5-pro", "gemini-1.5-pro", "gemini-2.0-pro-exp"}
        row_def = conn.execute("SELECT value FROM app_settings WHERE key = 'gemini_default_model'").fetchone()
        if row_def and row_def["value"] in deprecated_default:
            conn.execute(
                "UPDATE app_settings SET value = ? WHERE key = 'gemini_default_model'",
                (defaults["gemini_default_model"],),
            )
        row_str = conn.execute("SELECT value FROM app_settings WHERE key = 'gemini_strong_model'").fetchone()
        if row_str and row_str["value"] in deprecated_strong:
            conn.execute(
                "UPDATE app_settings SET value = ? WHERE key = 'gemini_strong_model'",
                (defaults["gemini_strong_model"],),
            )

        # Recover any submissions left stuck in 'grading' after a previous crash or restart
        conn.execute(
            "UPDATE submissions SET status = 'pending', updated_at = ? WHERE status = 'grading'",
            (now_iso(),),
        )
        # Clear any stale longitudinal anomaly flags on ungraded/errored submissions
        conn.execute(
            "UPDATE submissions SET anomaly_flag = 0, anomaly_reason = '', strict_mode_used = 0 WHERE status != 'completed' AND anomaly_flag != 0"
        )

        # Heal legacy corrupted student/submission metadata (e.g. broken PDF spaces or missing filename names)
        try:
            resync_all_metadata(conn)
        except Exception:
            pass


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


# ---------------- Student Classes (Portfolios) ----------------

def ensure_student_class(
    conn: sqlite3.Connection,
    ten_lop: str,
    mo_ta: str = "",
    auto_created: bool = True,
) -> dict[str, Any] | None:
    clean = " ".join((ten_lop or "").strip().split())
    if not clean:
        return None
    ts = now_iso()
    existing = conn.execute("SELECT * FROM student_classes WHERE ten_lop = ?", (clean,)).fetchone()
    if existing is None:
        conn.execute(
            """
            INSERT INTO student_classes (ten_lop, mo_ta, auto_created, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean, (mo_ta or "").strip(), 1 if auto_created else 0, ts, ts),
        )
    elif not auto_created:
        new_desc = (mo_ta or "").strip() if mo_ta else existing["mo_ta"]
        conn.execute(
            "UPDATE student_classes SET auto_created = 0, mo_ta = ?, updated_at = ? WHERE id = ?",
            (new_desc, ts, existing["id"]),
        )
    return _row_to_dict(conn.execute("SELECT * FROM student_classes WHERE ten_lop = ?", (clean,)).fetchone())


def list_student_classes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    distinct_rows = conn.execute(
        "SELECT DISTINCT TRIM(lop_hoc) AS lop FROM students WHERE TRIM(COALESCE(lop_hoc, '')) != ''"
    ).fetchall()
    for r in distinct_rows:
        ensure_student_class(conn, r["lop"], auto_created=True)

    rows = conn.execute(
        """
        SELECT c.*,
               COUNT(DISTINCT s.msv) AS student_count,
               SUM(CASE WHEN s.muc_do_chu_y = 'can_theo_doi_ky' THEN 1 ELSE 0 END) AS attention_count,
               AVG(CASE WHEN sub.diem_so IS NOT NULL THEN sub.diem_so END) AS avg_score
        FROM student_classes c
        LEFT JOIN students s ON TRIM(COALESCE(s.lop_hoc, '')) = c.ten_lop
        LEFT JOIN submissions sub ON sub.msv = s.msv
        GROUP BY c.id
        ORDER BY student_count DESC, c.ten_lop ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_student_classes_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    classes = list_student_classes(conn)
    total_students = int(conn.execute("SELECT COUNT(*) FROM students").fetchone()[0])
    unassigned_count = int(
        conn.execute("SELECT COUNT(*) FROM students WHERE TRIM(COALESCE(lop_hoc, '')) = ''").fetchone()[0]
    )
    return {
        "classes": classes,
        "total_students": total_students,
        "unassigned_count": unassigned_count,
    }


def create_student_class(conn: sqlite3.Connection, ten_lop: str, mo_ta: str = "") -> dict[str, Any]:
    clean = " ".join((ten_lop or "").strip().split())
    if not clean:
        raise ValueError("Tên lớp không được để trống.")
    res = ensure_student_class(conn, clean, mo_ta=mo_ta, auto_created=False)
    assert res is not None
    return res


def update_student_class(
    conn: sqlite3.Connection,
    class_id: int,
    ten_lop: str | None = None,
    mo_ta: str | None = None,
) -> dict[str, Any] | None:
    existing = conn.execute("SELECT * FROM student_classes WHERE id = ?", (class_id,)).fetchone()
    if existing is None:
        return None
    old_name = existing["ten_lop"]
    new_name = " ".join((ten_lop if ten_lop is not None else old_name).strip().split())
    if not new_name:
        raise ValueError("Tên lớp không được để trống.")
    new_desc = (mo_ta if mo_ta is not None else existing["mo_ta"] or "").strip()
    ts = now_iso()
    conn.execute(
        "UPDATE student_classes SET ten_lop = ?, mo_ta = ?, auto_created = 0, updated_at = ? WHERE id = ?",
        (new_name, new_desc, ts, class_id),
    )
    if new_name != old_name:
        conn.execute("UPDATE students SET lop_hoc = ?, updated_at = ? WHERE lop_hoc = ?", (new_name, ts, old_name))
        conn.execute("UPDATE assignments SET lop_hoc = ? WHERE lop_hoc = ?", (new_name, old_name))
    return _row_to_dict(conn.execute("SELECT * FROM student_classes WHERE id = ?", (class_id,)).fetchone())


def delete_student_class(conn: sqlite3.Connection, class_id: int) -> dict[str, Any] | None:
    existing = conn.execute("SELECT * FROM student_classes WHERE id = ?", (class_id,)).fetchone()
    if existing is None:
        return None
    name = existing["ten_lop"]
    ts = now_iso()
    conn.execute("UPDATE students SET lop_hoc = '', updated_at = ? WHERE lop_hoc = ?", (ts, name))
    conn.execute("UPDATE assignments SET lop_hoc = '' WHERE lop_hoc = ?", (name,))
    conn.execute("DELETE FROM student_classes WHERE id = ?", (class_id,))
    return {"deleted_class_id": class_id, "ten_lop": name}


def bulk_assign_students_class(conn: sqlite3.Connection, msvs: list[str], lop_hoc: str) -> int:
    clean_msvs = [str(m).strip() for m in (msvs or []) if str(m).strip()]
    if not clean_msvs:
        return 0
    clean_class = " ".join((lop_hoc or "").strip().split())
    if clean_class:
        ensure_student_class(conn, clean_class, auto_created=False)
    ts = now_iso()
    placeholders = ",".join("?" for _ in clean_msvs)
    cur = conn.execute(
        f"UPDATE students SET lop_hoc = ?, updated_at = ? WHERE msv IN ({placeholders})",
        tuple([clean_class, ts] + clean_msvs),
    )
    return int(cur.rowcount or 0)


# ---------------- Students ----------------

def upsert_student(
    conn: sqlite3.Connection,
    msv: str,
    ho_ten: str = "",
    chuyen_nganh: str = "",
    dob: str = "",
    muc_do_chu_y: str | None = None,
    ghi_chu_giang_vien: str | None = None,
    lop_hoc: str | None = None,
) -> dict[str, Any] | None:
    from app.services.metadata_extractor import normalize_class_name

    clean_msv = (msv or "").strip()
    if not clean_msv:
        return None
    ts = now_iso()
    existing = conn.execute("SELECT * FROM students WHERE msv = ?", (clean_msv,)).fetchone()
    derived_class = normalize_class_name(chuyen_nganh)
    if existing is None:
        init_class = (
            " ".join(lop_hoc.strip().split())
            if lop_hoc is not None
            else derived_class
        )
        if init_class:
            ensure_student_class(conn, init_class, auto_created=(lop_hoc is None))
        conn.execute(
            """
            INSERT INTO students (msv, ho_ten, chuyen_nganh, lop_hoc, dob, muc_do_chu_y, ghi_chu_giang_vien, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_msv,
                (ho_ten or "").strip(),
                (chuyen_nganh or "").strip(),
                init_class,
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
        if lop_hoc is not None:
            new_lop = " ".join(lop_hoc.strip().split())
            if new_lop:
                ensure_student_class(conn, new_lop, auto_created=False)
        else:
            existing_lop = (existing["lop_hoc"] or "").strip()
            new_lop = existing_lop or derived_class
            if new_lop and not existing_lop:
                ensure_student_class(conn, new_lop, auto_created=True)
        conn.execute(
            """
            UPDATE students
            SET ho_ten = ?, chuyen_nganh = ?, lop_hoc = ?, dob = ?, muc_do_chu_y = ?, ghi_chu_giang_vien = ?, updated_at = ?
            WHERE msv = ?
            """,
            (new_ho_ten, new_chuyen_nganh, new_lop, new_dob, new_muc_do, new_ghi_chu, ts, clean_msv),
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


def list_students(
    conn: sqlite3.Connection,
    search: str = "",
    attention_only: bool = False,
    lop_hoc: str | None = None,
) -> list[dict[str, Any]]:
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
    cls_filter = (lop_hoc or "").strip()
    for r in rows:
        item = dict(r)
        st_cls = (item.get("lop_hoc") or "").strip()
        if cls_filter and cls_filter != "__all__":
            if cls_filter == "__unassigned__":
                if st_cls:
                    continue
            elif st_cls != cls_filter:
                continue
        if attention_only and item["muc_do_chu_y"] != "can_theo_doi_ky":
            continue
        if q:
            hay = f"{item['msv']} {item['ho_ten']} {item['chuyen_nganh']} {st_cls}".lower()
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
    lop_hoc = " ".join((data.get("lop_hoc") or "").strip().split())
    if lop_hoc:
        ensure_student_class(conn, lop_hoc, auto_created=False)
    cur = conn.execute(
        """
        INSERT INTO assignments (tieu_de, cap_hoc, lop_hoc, de_bai, yeu_cau_va_rubric, thang_diem, buoc_lam_tron, sample_ids_json, ngay_tao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["tieu_de"].strip(),
            data.get("cap_hoc", "cu_nhan"),
            lop_hoc,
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
    lop_val = updates.get("lop_hoc", existing.get("lop_hoc", ""))
    lop_hoc = " ".join((lop_val or "").strip().split())
    if lop_hoc:
        ensure_student_class(conn, lop_hoc, auto_created=False)
    merged = {
        "tieu_de": updates.get("tieu_de", existing["tieu_de"]),
        "cap_hoc": updates.get("cap_hoc", existing["cap_hoc"]),
        "lop_hoc": lop_hoc,
        "de_bai": updates.get("de_bai", existing["de_bai"]),
        "yeu_cau_va_rubric": updates.get("yeu_cau_va_rubric", existing["yeu_cau_va_rubric"]),
        "thang_diem": float(updates.get("thang_diem", existing["thang_diem"])),
        "buoc_lam_tron": float(updates.get("buoc_lam_tron", existing["buoc_lam_tron"])),
        "sample_ids": updates.get("sample_ids", existing["sample_ids"]),
    }
    conn.execute(
        """
        UPDATE assignments
        SET tieu_de = ?, cap_hoc = ?, lop_hoc = ?, de_bai = ?, yeu_cau_va_rubric = ?, thang_diem = ?, buoc_lam_tron = ?, sample_ids_json = ?
        WHERE id = ?
        """,
        (
            merged["tieu_de"],
            merged["cap_hoc"],
            merged["lop_hoc"],
            merged["de_bai"],
            merged["yeu_cau_va_rubric"],
            merged["thang_diem"],
            merged["buoc_lam_tron"],
            json.dumps(merged["sample_ids"], ensure_ascii=False),
            assignment_id,
        ),
    )
    return get_assignment(conn, assignment_id)


def _prune_orphan_students(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        """
        DELETE FROM students
        WHERE msv NOT IN (
            SELECT DISTINCT msv FROM submissions
            WHERE msv IS NOT NULL AND TRIM(msv) != ''
        )
        """
    )
    conn.execute(
        """
        DELETE FROM student_classes
        WHERE auto_created = 1
          AND ten_lop NOT IN (SELECT DISTINCT TRIM(lop_hoc) FROM students WHERE TRIM(COALESCE(lop_hoc, '')) != '')
          AND ten_lop NOT IN (SELECT DISTINCT TRIM(lop_hoc) FROM assignments WHERE TRIM(COALESCE(lop_hoc, '')) != '')
        """
    )
    return int(cur.rowcount or 0)


def delete_all_assignments(conn: sqlite3.Connection) -> dict[str, int]:
    asg_count = int(conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0])
    sub_count = int(conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0])
    conn.execute("DELETE FROM nestor_chats")
    conn.execute("DELETE FROM submissions")
    conn.execute("DELETE FROM assignments")
    pruned = _prune_orphan_students(conn)
    return {
        "deleted_assignments": asg_count,
        "deleted_submissions": sub_count,
        "pruned_students": pruned,
    }


def delete_assignment(conn: sqlite3.Connection, assignment_id: int) -> dict[str, int] | None:
    if get_assignment(conn, assignment_id) is None:
        return None
    conn.execute(
        "DELETE FROM nestor_chats WHERE submission_id IN (SELECT id FROM submissions WHERE assignment_id = ?)",
        (assignment_id,),
    )
    sub_cur = conn.execute("DELETE FROM submissions WHERE assignment_id = ?", (assignment_id,))
    deleted_submissions = int(sub_cur.rowcount or 0)
    conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    pruned = _prune_orphan_students(conn)
    return {
        "deleted_assignment_id": assignment_id,
        "deleted_submissions": deleted_submissions,
        "pruned_students": pruned,
    }


def delete_submission(conn: sqlite3.Connection, submission_id: int) -> dict[str, int] | None:
    if get_submission(conn, submission_id) is None:
        return None
    conn.execute("DELETE FROM nestor_chats WHERE submission_id = ?", (submission_id,))
    conn.execute("DELETE FROM submissions WHERE id = ?", (submission_id,))
    pruned = _prune_orphan_students(conn)
    return {
        "deleted_submission_id": submission_id,
        "pruned_students": pruned,
    }


def resync_all_metadata(conn: sqlite3.Connection, assignment_id: int | None = None) -> dict[str, int]:
    from app.services.metadata_extractor import (
        _normalize_person_name_case,
        _repair_pdf_spaced_vietnamese,
        extract_student_metadata,
        has_broken_vi_spacing,
        is_plausible_person_name,
    )

    if assignment_id is not None:
        rows = conn.execute(
            "SELECT * FROM submissions WHERE assignment_id = ? ORDER BY id ASC",
            (assignment_id,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM submissions ORDER BY id ASC").fetchall()

    updated_submissions = 0
    ts = now_iso()

    for row in rows:
        sub = dict(row)
        meta = extract_student_metadata(sub.get("raw_text", ""), sub.get("source_name", ""))
        cur_name = (sub.get("extracted_ho_ten") or "").strip()
        cur_msv = (sub.get("msv") or sub.get("extracted_msv") or "").strip()
        cur_major = (sub.get("extracted_chuyen_nganh") or "").strip()
        cur_dob = (sub.get("extracted_dob") or "").strip()

        extracted_name = (meta.get("extracted_ho_ten") or "").strip()
        new_name = cur_name
        if extracted_name:
            cur_bad = (
                not cur_name
                or not is_plausible_person_name(cur_name)
                or has_broken_vi_spacing(cur_name)
                or "  " in cur_name
                or (
                    extracted_name.replace(" ", "").lower() == cur_name.replace(" ", "").lower()
                    and extracted_name != cur_name
                )
                or (_normalize_person_name_case(cur_name) != cur_name)
            )
            if cur_bad:
                new_name = extracted_name
        elif cur_name and has_broken_vi_spacing(cur_name):
            repaired = _normalize_person_name_case(_repair_pdf_spaced_vietnamese(cur_name))
            if is_plausible_person_name(repaired):
                new_name = repaired

        new_msv = cur_msv or (meta.get("extracted_msv") or "").strip()
        new_major = cur_major or (meta.get("extracted_chuyen_nganh") or "").strip()
        new_dob = cur_dob or (meta.get("extracted_dob") or "").strip()
        still_missing = 1 if (not new_name or not new_msv) else 0

        if (
            new_name != cur_name
            or new_msv != cur_msv
            or new_major != cur_major
            or new_dob != cur_dob
            or still_missing != int(sub.get("metadata_missing") or 0)
            or (new_msv and (sub.get("msv") or "") != new_msv)
        ):
            updated_submissions += 1
            if new_msv:
                existing_st = get_student(conn, new_msv)
                st_name = new_name
                if existing_st and existing_st.get("ho_ten"):
                    ex_name = existing_st["ho_ten"].strip()
                    if (
                        is_plausible_person_name(ex_name)
                        and not has_broken_vi_spacing(ex_name)
                        and _normalize_person_name_case(ex_name) == ex_name
                    ):
                        st_name = ex_name
                upsert_student(
                    conn,
                    msv=new_msv,
                    ho_ten=st_name,
                    chuyen_nganh=new_major,
                    dob=new_dob,
                )
            conn.execute(
                """
                UPDATE submissions
                SET msv = ?, extracted_ho_ten = ?, extracted_msv = ?,
                    extracted_chuyen_nganh = ?, extracted_dob = ?,
                    metadata_missing = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_msv or None,
                    new_name,
                    new_msv,
                    new_major,
                    new_dob,
                    still_missing,
                    ts,
                    sub["id"],
                ),
            )

    # Also heal any student rows whose own ho_ten is missing, broken, or ALL-CAPS
    updated_students = 0
    student_rows = conn.execute("SELECT * FROM students").fetchall()
    for st_row in student_rows:
        st = dict(st_row)
        msv = st["msv"]
        cur_st_name = (st.get("ho_ten") or "").strip()
        needs_fix = (
            not cur_st_name
            or not is_plausible_person_name(cur_st_name)
            or has_broken_vi_spacing(cur_st_name)
            or "  " in cur_st_name
            or _normalize_person_name_case(cur_st_name) != cur_st_name
        )
        if not needs_fix:
            continue

        best_name = ""
        linked_subs = conn.execute(
            "SELECT extracted_ho_ten, source_name, raw_text FROM submissions WHERE msv = ? ORDER BY id DESC",
            (msv,),
        ).fetchall()
        for lsub in linked_subs:
            cand = (lsub["extracted_ho_ten"] or "").strip()
            if cand and is_plausible_person_name(cand) and not has_broken_vi_spacing(cand):
                best_name = _normalize_person_name_case(cand)
                break
            meta = extract_student_metadata(lsub["raw_text"] or "", lsub["source_name"] or "")
            if meta.get("extracted_ho_ten"):
                best_name = meta["extracted_ho_ten"]
                break

        if not best_name and cur_st_name:
            repaired = _normalize_person_name_case(_repair_pdf_spaced_vietnamese(cur_st_name))
            if is_plausible_person_name(repaired):
                best_name = repaired

        if best_name and best_name != cur_st_name:
            conn.execute(
                "UPDATE students SET ho_ten = ?, updated_at = ? WHERE msv = ?",
                (best_name, ts, msv),
            )
            updated_students += 1

    # Backfill student class (lop_hoc) when empty from assignment class or normalized major
    from app.services.metadata_extractor import normalize_class_name

    unclassed_rows = conn.execute(
        "SELECT msv, chuyen_nganh FROM students WHERE TRIM(COALESCE(lop_hoc, '')) = ''"
    ).fetchall()
    for ust in unclassed_rows:
        msv = ust["msv"]
        inferred_class = ""
        asg_cls_row = conn.execute(
            """
            SELECT a.lop_hoc, sub.extracted_chuyen_nganh
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            WHERE sub.msv = ?
            ORDER BY sub.id DESC
            """,
            (msv,),
        ).fetchall()
        for r in asg_cls_row:
            a_cls = (r["lop_hoc"] or "").strip()
            if a_cls:
                inferred_class = a_cls
                break
            c_norm = normalize_class_name(r["extracted_chuyen_nganh"] or "")
            if c_norm:
                inferred_class = c_norm
                break
        if not inferred_class:
            inferred_class = normalize_class_name(ust["chuyen_nganh"] or "")
        if inferred_class:
            ensure_student_class(conn, inferred_class, auto_created=True)
            conn.execute(
                "UPDATE students SET lop_hoc = ?, updated_at = ? WHERE msv = ?",
                (inferred_class, ts, msv),
            )

    return {
        "updated_submissions": updated_submissions,
        "updated_students": updated_students,
    }


# ---------------- Submissions ----------------

def parse_submission_row(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["layer1_metrics"] = _safe_json_loads(d.get("layer1_metrics_json"), {})
    d["rubric_breakdown"] = _safe_json_loads(d.get("rubric_breakdown_json"), [])
    d["common_errors"] = _safe_json_loads(d.get("common_errors_json"), [])
    d["diem_manh"] = _safe_json_loads(d.get("diem_manh_json"), [])
    d["diem_can_cai_thien"] = _safe_json_loads(d.get("diem_can_cai_thien_json"), [])
    d["goi_y_sua_bai"] = _safe_json_loads(d.get("goi_y_sua_bai_json"), [])
    d["citation_checks"] = _safe_json_loads(d.get("citation_checks_json"), [])
    d["ai_flagged_passages"] = _safe_json_loads(d.get("ai_flagged_passages_json"), [])
    d["oral_questions"] = _safe_json_loads(d.get("oral_questions_json"), [])
    d["grounding_sources"] = _safe_json_loads(d.get("grounding_sources_json"), [])
    return d


def create_submission(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.metadata_extractor import normalize_class_name

    ts = now_iso()
    msv = (payload.get("msv") or payload.get("extracted_msv") or "").strip() or None
    if msv:
        asg = get_assignment(conn, int(payload["assignment_id"]))
        asg_class = (asg.get("lop_hoc") or "").strip() if asg else ""
        derived_class = asg_class or normalize_class_name(payload.get("extracted_chuyen_nganh", ""))
        upsert_student(
            conn,
            msv=msv,
            ho_ten=payload.get("extracted_ho_ten", ""),
            chuyen_nganh=payload.get("extracted_chuyen_nganh", ""),
            dob=payload.get("extracted_dob", ""),
            lop_hoc=derived_class if asg_class else None,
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
        "diem_manh": "diem_manh_json",
        "diem_can_cai_thien": "diem_can_cai_thien_json",
        "goi_y_sua_bai": "goi_y_sua_bai_json",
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
