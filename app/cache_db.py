import re
from contextlib import contextmanager
import os
import uuid
import json
import sqlite3
from collections import Counter
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.date_utils import normalize_date_str
from app.paths import get_db_path, get_recovery_journal_path

FL_SYNONYMS = {"фл", "физ. лицо", "физ лицо", "физ. лицо (фл)", "физлицо"}
OFFLINE_ROW_BASE = 1_000_000


def is_individual_client(name: str) -> bool:
    return (name or "").strip().lower() in FL_SYNONYMS


_STRICT_DMY_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_FIX_SEP_DATE_RE = re.compile(r"^(\d{1,2})\s*[.,;/\-]+\s*(\d{1,2})\s*[.,;/\-]+\s*(\d{2,4})$")
_FIX_DDMM_DOT_YYYY_RE = re.compile(r"^(\d{2})(\d{2})[.,;/\-]+(\d{4})$")
_FIX_DD_DOT_MMYYYY_RE = re.compile(r"^(\d{2})[.,;/\-]+(\d{2})(\d{4})$")
_FIX_8DIGITS_RE = re.compile(r"^(\d{2})(\d{2})(\d{4})$")


def make_tech_mark_key(scope: str, file_id: str, sheet_name: str, row_num: int) -> str:
    sc = str(scope or "printers").strip().lower()
    fid = str(file_id or "").strip()
    sh = str(sheet_name or "").strip()
    rn = int(row_num or 0)
    if not fid or not sh or rn < 2:
        return ""
    return f"{sc}|{fid}|{sh}|{rn}"


def is_valid_calendar_date_str(
    s: str,
    min_year: int = 1995,
    max_year: Optional[int] = None,
    max_future_days: int = 45,
) -> bool:
    txt = str(s or "").strip()
    m = _STRICT_DMY_RE.match(txt)
    if not m:
        return False
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    now_dt = datetime.now()
    eff_max_year = int(max_year) if max_year is not None else (now_dt.year + 1)
    if not (min_year <= y <= eff_max_year):
        return False
    try:
        parsed_dt = datetime(y, mo, d)
    except ValueError:
        return False
    if max_future_days >= 0 and parsed_dt > (now_dt + timedelta(days=int(max_future_days))):
        return False
    return True


def sanitize_date_str(raw: str, slash_order: str = "auto") -> str:
    """
    Normalizes sheet date cells while:
      - Auto-fixing common punctuation typos ('25.09,2026', '27..03.2020', '2708.2025', '29,05.2020')
      - Rejecting free text notes ('напоминалка', 'новый 5600руб', 'рек новые', 'еэс') and impossible years ('2926')
    Returns 'dd.mm.yyyy' or '' if not a valid calendar date.
    """
    s = str(raw or "").strip()
    if not s:
        return ""

    # Fast path via existing normalize_date_str
    try:
        norm = normalize_date_str(s, slash_order=slash_order)
    except TypeError:
        norm = normalize_date_str(s)
    if is_valid_calendar_date_str(norm):
        return norm

    # Repair punctuation / missing-dot typos (only if string contains no letters)
    if not re.search(r"[A-Za-zА-Яа-яЁё]", s):
        s_clean = re.sub(r"\s+", "", s)
        # Replace commas/semicolons/repeated dots with single dot
        m1 = _FIX_SEP_DATE_RE.match(s)
        if m1:
            d_i, m_i, y_i = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
            if y_i < 100:
                y_i += 2000
            cand = f"{d_i:02d}.{m_i:02d}.{y_i:04d}"
            if is_valid_calendar_date_str(cand):
                return cand
            if 1 <= d_i <= 12 and 1 <= m_i <= 31:
                cand_sw = f"{m_i:02d}.{d_i:02d}.{y_i:04d}"
                if is_valid_calendar_date_str(cand_sw):
                    return cand_sw
        for rx in (_FIX_DDMM_DOT_YYYY_RE, _FIX_DD_DOT_MMYYYY_RE, _FIX_8DIGITS_RE):
            m2 = rx.match(s_clean)
            if m2:
                cand = f"{int(m2.group(1)):02d}.{int(m2.group(2)):02d}.{int(m2.group(3)):04d}"
                if is_valid_calendar_date_str(cand):
                    return cand
    return ""


def _resolve_canonical_name(raw: str, rename_map: Dict[str, str]) -> str:
    """Resolves a name through chained rename_map rules (case-insensitive keys, preserving canonical case)."""
    val = str(raw or "").strip()
    if not val or not rename_map:
        return val
    seen_low = set()
    cur = val
    for _ in range(12):
        low = cur.lower()
        nxt = rename_map.get(low)
        if not nxt:
            break
        nxt_clean = str(nxt).strip()
        if not nxt_clean:
            break
        if nxt_clean.lower() == low:
            cur = nxt_clean
            break
        if low in seen_low:
            break
        seen_low.add(low)
        cur = nxt_clean
    return cur



def make_audit_record_key(rec: Dict[str, Any]) -> str:
    """Stable key matching a cartridge record across row shifts and offline->online sync."""
    org = str(rec.get("org") or "").strip().lower()
    cart = str(rec.get("cartridge") or "").strip().lower()
    num = str(rec.get("number") or "").strip().lower()
    dt = str(rec.get("date_str") or "").strip()
    return f"{org}|{cart}|{num}|{dt}"

class CacheDB:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or get_db_path()
        self._in_flight_add_ids: set = set()
        self._unfinished_marks_cache: Optional[set] = None
        self._unfinished_marks_ts: float = 0.0
        self._init_schema()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=25.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA cache_size=-16000;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    row_num INTEGER NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    org TEXT NOT NULL DEFAULT '',
                    org_lower TEXT NOT NULL DEFAULT '',
                    org_explicit INTEGER NOT NULL DEFAULT -1,
                    cartridge TEXT NOT NULL DEFAULT '',
                    cartridge_lower TEXT NOT NULL DEFAULT '',
                    number TEXT NOT NULL DEFAULT '',
                    work TEXT NOT NULL DEFAULT '',
                    work_lower TEXT NOT NULL DEFAULT '',
                    master TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    wear INTEGER NOT NULL DEFAULT 0,
                    comment TEXT NOT NULL DEFAULT '',
                    comment_lower TEXT NOT NULL DEFAULT '',
                    billed INTEGER NOT NULL DEFAULT 0,
                    details_json TEXT NOT NULL DEFAULT '',
                    pending INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_records_number ON records(number);
                CREATE INDEX IF NOT EXISTS idx_records_org ON records(org_lower);
                CREATE INDEX IF NOT EXISTS idx_records_cartridge ON records(cartridge_lower);
                CREATE INDEX IF NOT EXISTS idx_records_file_sheet ON records(file_id, sheet_name);

                CREATE TABLE IF NOT EXISTS sync_meta (
                    file_id TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    row_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (file_id, sheet_name)
                );

                CREATE TABLE IF NOT EXISTS app_meta (
                    meta_key TEXT PRIMARY KEY,
                    meta_value TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS catalog_orgs (
                    org TEXT PRIMARY KEY,
                    org_lower TEXT NOT NULL,
                    usage_count INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS catalog_models (
                    model TEXT PRIMARY KEY,
                    model_lower TEXT NOT NULL,
                    is_inkjet INTEGER NOT NULL DEFAULT 0,
                    usage_count INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS pending_ops (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    op_type TEXT NOT NULL,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL DEFAULT '',
                    sheet_name TEXT NOT NULL DEFAULT '',
                    local_record_id INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS price_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'laser_mono',
                    brand TEXT NOT NULL DEFAULT '',
                    cartridge TEXT NOT NULL DEFAULT '',
                    printers TEXT NOT NULL DEFAULT '',
                    construct_type TEXT NOT NULL DEFAULT 'Всё-в-одном',
                    yield_pages INTEGER NOT NULL DEFAULT 0,
                    volume_ml TEXT NOT NULL DEFAULT '',
                    refill_price INTEGER NOT NULL DEFAULT 0,
                    refill_orig_price INTEGER NOT NULL DEFAULT 0,
                    refill_cogs INTEGER NOT NULL DEFAULT 0,
                    repairs_json TEXT NOT NULL DEFAULT '{}',
                    is_ours INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_price_cat_brand ON price_items(category, brand);

                CREATE TABLE IF NOT EXISTS record_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_uid TEXT UNIQUE NOT NULL,
                    file_id TEXT NOT NULL DEFAULT '',
                    sheet_name TEXT NOT NULL DEFAULT '',
                    row_num INTEGER NOT NULL DEFAULT 0,
                    record_key TEXT NOT NULL DEFAULT '',
                    local_record_id INTEGER NOT NULL DEFAULT 0,
                    action TEXT NOT NULL DEFAULT '',
                    user_name TEXT NOT NULL DEFAULT '',
                    user_avatar TEXT NOT NULL DEFAULT 'cap_master',
                    timestamp_str TEXT NOT NULL DEFAULT '',
                    details TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_audit_file_row ON record_audit(file_id, sheet_name, row_num);
                CREATE INDEX IF NOT EXISTS idx_audit_key ON record_audit(file_id, sheet_name, record_key);

                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id TEXT PRIMARY KEY,
                    user_name TEXT NOT NULL DEFAULT '',
                    user_avatar TEXT NOT NULL DEFAULT 'cap_master',
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    msg_uid TEXT UNIQUE NOT NULL,
                    peer_uid TEXT NOT NULL,
                    peer_name TEXT NOT NULL DEFAULT '',
                    peer_avatar TEXT NOT NULL DEFAULT 'cap_master',
                    direction TEXT NOT NULL DEFAULT 'in',
                    kind TEXT NOT NULL DEFAULT 'text',
                    text TEXT NOT NULL DEFAULT '',
                    file_name TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    timestamp_str TEXT NOT NULL DEFAULT '',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    is_edited INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_chat_peer ON chat_messages(peer_uid, id);
                CREATE INDEX IF NOT EXISTS idx_chat_unread ON chat_messages(peer_uid, is_read);

                CREATE TABLE IF NOT EXISTS arcade_scores (
                    game_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    user_name TEXT NOT NULL DEFAULT '',
                    user_avatar TEXT NOT NULL DEFAULT 'cap_master',
                    best_score INTEGER NOT NULL DEFAULT 0,
                    achieved_at TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (game_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_arcade_game_score ON arcade_scores(game_id, best_score DESC);

                CREATE TABLE IF NOT EXISTS typo_services (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL DEFAULT 'Печать документов',
                    name TEXT NOT NULL DEFAULT '',
                    unit TEXT NOT NULL DEFAULT 'шт',
                    price INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS typo_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_uid TEXT UNIQUE NOT NULL,
                    order_num INTEGER NOT NULL DEFAULT 0,
                    client TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    urgent INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'new',
                    items_json TEXT NOT NULL DEFAULT '[]',
                    files_json TEXT NOT NULL DEFAULT '[]',
                    comment TEXT NOT NULL DEFAULT '',
                    created_by_uid TEXT NOT NULL DEFAULT '',
                    created_by_name TEXT NOT NULL DEFAULT '',
                    created_by_avatar TEXT NOT NULL DEFAULT 'cap_master',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_by_name TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    updated_ts REAL NOT NULL DEFAULT 0,
                    history_json TEXT NOT NULL DEFAULT '[]',
                    deleted INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_typo_orders_status ON typo_orders(deleted, status, order_num);

                CREATE TABLE IF NOT EXISTS printer_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    row_num INTEGER NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    client TEXT NOT NULL DEFAULT '',
                    client_lower TEXT NOT NULL DEFAULT '',
                    receipt TEXT NOT NULL DEFAULT '',
                    receipt_lower TEXT NOT NULL DEFAULT '',
                    device TEXT NOT NULL DEFAULT '',
                    device_lower TEXT NOT NULL DEFAULT '',
                    serial TEXT NOT NULL DEFAULT '',
                    serial_lower TEXT NOT NULL DEFAULT '',
                    counter TEXT NOT NULL DEFAULT '',
                    work TEXT NOT NULL DEFAULT '',
                    work_lower TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    master TEXT NOT NULL DEFAULT '',
                    master_lower TEXT NOT NULL DEFAULT '',
                    work_time TEXT NOT NULL DEFAULT '',
                    cost TEXT NOT NULL DEFAULT '',
                    comment TEXT NOT NULL DEFAULT '',
                    pending INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_printers_serial ON printer_records(serial_lower);
                CREATE INDEX IF NOT EXISTS idx_printers_client ON printer_records(client_lower);
                CREATE INDEX IF NOT EXISTS idx_printers_device ON printer_records(device_lower);
                CREATE INDEX IF NOT EXISTS idx_printers_file_sheet ON printer_records(file_id, sheet_name);

                CREATE TABLE IF NOT EXISTS catalog_devices (
                    device TEXT PRIMARY KEY,
                    device_lower TEXT NOT NULL,
                    usage_count INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS computer_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    sheet_name TEXT NOT NULL,
                    row_num INTEGER NOT NULL,
                    is_archive INTEGER NOT NULL DEFAULT 0,
                    client TEXT NOT NULL DEFAULT '',
                    client_lower TEXT NOT NULL DEFAULT '',
                    receipt TEXT NOT NULL DEFAULT '',
                    receipt_lower TEXT NOT NULL DEFAULT '',
                    dev_type TEXT NOT NULL DEFAULT '',
                    dev_type_lower TEXT NOT NULL DEFAULT '',
                    device TEXT NOT NULL DEFAULT '',
                    device_lower TEXT NOT NULL DEFAULT '',
                    serial TEXT NOT NULL DEFAULT '',
                    serial_lower TEXT NOT NULL DEFAULT '',
                    work TEXT NOT NULL DEFAULT '',
                    work_lower TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    master TEXT NOT NULL DEFAULT '',
                    master_lower TEXT NOT NULL DEFAULT '',
                    ext_master TEXT NOT NULL DEFAULT '',
                    ext_master_lower TEXT NOT NULL DEFAULT '',
                    ext_payout INTEGER NOT NULL DEFAULT 0,
                    cost TEXT NOT NULL DEFAULT '',
                    total_rub INTEGER NOT NULL DEFAULT 0,
                    our_revenue INTEGER NOT NULL DEFAULT 0,
                    comment TEXT NOT NULL DEFAULT '',
                    billed INTEGER NOT NULL DEFAULT 0,
                    pending INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_computers_serial ON computer_records(serial_lower);
                CREATE INDEX IF NOT EXISTS idx_computers_client ON computer_records(client_lower);
                CREATE INDEX IF NOT EXISTS idx_computers_receipt ON computer_records(receipt_lower);
                CREATE INDEX IF NOT EXISTS idx_computers_device ON computer_records(device_lower);
                CREATE INDEX IF NOT EXISTS idx_computers_file_sheet ON computer_records(file_id, sheet_name);

                CREATE TABLE IF NOT EXISTS work_buffer_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL DEFAULT '',
                    sheet_name TEXT NOT NULL DEFAULT '',
                    batch_key TEXT NOT NULL,
                    org TEXT NOT NULL DEFAULT '',
                    cartridge TEXT NOT NULL DEFAULT '',
                    number TEXT NOT NULL DEFAULT '',
                    work TEXT NOT NULL DEFAULT '',
                    master TEXT NOT NULL DEFAULT '',
                    date_str TEXT NOT NULL DEFAULT '',
                    wear INTEGER NOT NULL DEFAULT 0,
                    comment TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '',
                    is_inkjet INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_wbuf_file_batch ON work_buffer_items(file_id, batch_key);
                CREATE INDEX IF NOT EXISTS idx_wbuf_number ON work_buffer_items(number);
                """
            )
            rec_cols = {row["name"] for row in conn.execute("PRAGMA table_info(records)").fetchall()}
            if "pending" not in rec_cols:
                conn.execute("ALTER TABLE records ADD COLUMN pending INTEGER NOT NULL DEFAULT 0")
            chat_cols = {row["name"] for row in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
            if "is_edited" not in chat_cols:
                conn.execute("ALTER TABLE chat_messages ADD COLUMN is_edited INTEGER NOT NULL DEFAULT 0")
            if "org_explicit" not in rec_cols:
                # -1 means "legacy row before v0.1.5 -> fall back to automatic consecutive comparison"
                conn.execute("ALTER TABLE records ADD COLUMN org_explicit INTEGER NOT NULL DEFAULT -1")

            org_cols = {row["name"] for row in conn.execute("PRAGMA table_info(catalog_orgs)").fetchall()}
            if "usage_count" not in org_cols:
                conn.execute("ALTER TABLE catalog_orgs ADD COLUMN usage_count INTEGER NOT NULL DEFAULT 1")

            mod_cols = {row["name"] for row in conn.execute("PRAGMA table_info(catalog_models)").fetchall()}
            if "usage_count" not in mod_cols:
                conn.execute("ALTER TABLE catalog_models ADD COLUMN usage_count INTEGER NOT NULL DEFAULT 1")

            prn_cols = {row["name"] for row in conn.execute("PRAGMA table_info(printer_records)").fetchall()}
            if "receipt" not in prn_cols:
                conn.execute("ALTER TABLE printer_records ADD COLUMN receipt TEXT NOT NULL DEFAULT ''")
            if "receipt_lower" not in prn_cols:
                conn.execute("ALTER TABLE printer_records ADD COLUMN receipt_lower TEXT NOT NULL DEFAULT ''")
            if "billed" not in prn_cols:
                conn.execute("ALTER TABLE printer_records ADD COLUMN billed INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_printers_receipt ON printer_records(receipt_lower)")

            op_cols = {row["name"] for row in conn.execute("PRAGMA table_info(pending_ops)").fetchall()}
            if "attempts" not in op_cols:
                conn.execute("ALTER TABLE pending_ops ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if "last_error" not in op_cols:
                conn.execute("ALTER TABLE pending_ops ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")

            typo_cols = {row["name"] for row in conn.execute("PRAGMA table_info(typo_orders)").fetchall()}
            if "deadline_requested" not in typo_cols:
                conn.execute("ALTER TABLE typo_orders ADD COLUMN deadline_requested TEXT NOT NULL DEFAULT ''")
            if "deadline_agreed" not in typo_cols:
                conn.execute("ALTER TABLE typo_orders ADD COLUMN deadline_agreed TEXT NOT NULL DEFAULT ''")
            if "deadline_status" not in typo_cols:
                conn.execute("ALTER TABLE typo_orders ADD COLUMN deadline_status TEXT NOT NULL DEFAULT ''")
            if "deadline_by" not in typo_cols:
                conn.execute("ALTER TABLE typo_orders ADD COLUMN deadline_by TEXT NOT NULL DEFAULT ''")

            # Auto-normalize any legacy slash/ISO dates already stored in cache.db
            bad_dates = conn.execute(
                "SELECT DISTINCT date_str FROM records WHERE date_str LIKE '%/%' OR date_str LIKE '%-%'"
            ).fetchall()
            updates = []
            for row in bad_dates:
                old_d = row["date_str"]
                new_d = normalize_date_str(old_d)
                if new_d and new_d != old_d:
                    updates.append((new_d, old_d))
            if updates:
                conn.executemany("UPDATE records SET date_str = ? WHERE date_str = ?", updates)

            # Collapse any legacy case-only duplicates (e.g. '85A' + '85a', 'ML2850' + 'ml2850')
            # and enforce case-insensitive uniqueness at the SQLite index level.
            self._deduplicate_catalogs_case_insensitive_locked(conn)
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_catalog_orgs_lower_uniq ON catalog_orgs(org_lower)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_catalog_models_lower_uniq ON catalog_models(model_lower)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_catalog_devices_lower_uniq ON catalog_devices(device_lower)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deleted_trash (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    file_id TEXT NOT NULL DEFAULT '',
                    file_name TEXT NOT NULL DEFAULT '',
                    sheet_name TEXT NOT NULL DEFAULT '',
                    row_num INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    deleted_at TEXT NOT NULL DEFAULT '',
                    deleted_ts REAL NOT NULL DEFAULT 0,
                    restored INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deleted_trash_ts ON deleted_trash(restored, deleted_ts DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_records_scope_row ON records(file_id, sheet_name, row_num)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_printer_scope_row ON printer_records(file_id, sheet_name, row_num)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_computer_scope_row ON computer_records(file_id, sheet_name, row_num)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_ops_scope ON pending_ops(file_id, sheet_name, op_type)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pending_ops_local_id ON pending_ops(local_record_id)")
            cutoff_30d = time.time() - 30.0 * 86400.0
            conn.execute("DELETE FROM deleted_trash WHERE deleted_ts > 0 AND deleted_ts < ?", (cutoff_30d,))
            self._cleanup_corrupt_dates_once_locked(conn)

    @staticmethod
    def _date_sort_sql_and_cutoff() -> Tuple[str, str]:
        """
        Strict SQLite expression converting valid dd.mm.yyyy dates (2000..today+2d) into yyyy-mm-dd,
        while mapping text notes ('рек новые', 'еэс'), malformed typos, and future-year typos ('2926', '2027')
        to '0000-00-00' so real recent records always stay at the bottom of Global Search.
        """
        cutoff = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
        expr = (
            "CASE WHEN length(date_str) = 10"
            " AND substr(date_str, 3, 1) = '.' AND substr(date_str, 6, 1) = '.'"
            " AND substr(date_str, 7, 4) GLOB '[0-9][0-9][0-9][0-9]'"
            " AND substr(date_str, 4, 2) GLOB '[0-9][0-9]'"
            " AND substr(date_str, 1, 2) GLOB '[0-9][0-9]'"
            " AND CAST(substr(date_str, 7, 4) AS INTEGER) BETWEEN 2000 AND 2100"
            " AND CAST(substr(date_str, 4, 2) AS INTEGER) BETWEEN 1 AND 12"
            " AND CAST(substr(date_str, 1, 2) AS INTEGER) BETWEEN 1 AND 31"
            " AND (substr(date_str, 7, 4) || '-' || substr(date_str, 4, 2) || '-' || substr(date_str, 1, 2)) <= ?"
            " THEN substr(date_str, 7, 4) || '-' || substr(date_str, 4, 2) || '-' || substr(date_str, 1, 2)"
            " ELSE '0000-00-00' END"
        )
        return expr, cutoff

    def _cleanup_corrupt_dates_once_locked(self, conn: sqlite3.Connection) -> None:
        """
        One-time migration (v2) on existing cache.db:
          - Repairs typo dates ('25.09,2026', '27..03.2020', '2708.2025', '29,05.2020')
          - Replaces text notes and future-year typos ('2029', '2926') with the nearest preceding valid date.
        """
        flag = conn.execute("SELECT meta_value FROM app_meta WHERE meta_key = 'dates_cleaned_v2'").fetchone()
        if flag is not None and str(flag["meta_value"] or "") == "1":
            return

        now_dt = datetime.now()
        max_y = now_dt.year + 1
        cutoff_iso = (now_dt + timedelta(days=45)).strftime("%Y-%m-%d")

        for tbl in ("records", "printer_records", "computer_records"):
            bad_sheets = conn.execute(
                f"""
                SELECT DISTINCT file_id, sheet_name FROM {tbl}
                WHERE date_str != '' AND NOT (
                    length(date_str) = 10
                    AND substr(date_str, 3, 1) = '.'
                    AND substr(date_str, 6, 1) = '.'
                    AND substr(date_str, 7, 4) GLOB '[0-9][0-9][0-9][0-9]'
                    AND substr(date_str, 4, 2) GLOB '[0-9][0-9]'
                    AND substr(date_str, 1, 2) GLOB '[0-9][0-9]'
                    AND CAST(substr(date_str, 7, 4) AS INTEGER) BETWEEN 1995 AND ?
                    AND CAST(substr(date_str, 4, 2) AS INTEGER) BETWEEN 1 AND 12
                    AND CAST(substr(date_str, 1, 2) AS INTEGER) BETWEEN 1 AND 31
                    AND (substr(date_str, 7, 4) || '-' || substr(date_str, 4, 2) || '-' || substr(date_str, 1, 2)) <= ?
                )
                """,
                (max_y, cutoff_iso),
            ).fetchall()
            for bs in bad_sheets:
                fid = bs["file_id"]
                sname = bs["sheet_name"]
                rows = conn.execute(
                    f"SELECT id, date_str FROM {tbl} WHERE file_id = ? AND sheet_name = ? ORDER BY row_num ASC, id ASC",
                    (fid, sname),
                ).fetchall()
                last_valid = ""
                to_fix: List[Tuple[str, int]] = []
                for r in rows:
                    raw_d = str(r["date_str"] or "").strip()
                    if is_valid_calendar_date_str(raw_d):
                        last_valid = raw_d
                        continue
                    fixed = sanitize_date_str(raw_d)
                    if fixed:
                        last_valid = fixed
                        if fixed != raw_d:
                            to_fix.append((fixed, int(r["id"])))
                    elif raw_d:
                        to_fix.append((last_valid, int(r["id"])))
                if to_fix:
                    conn.executemany(f"UPDATE {tbl} SET date_str = ? WHERE id = ?", to_fix)

        conn.execute(
            "INSERT INTO app_meta (meta_key, meta_value) VALUES ('dates_cleaned_v2', '1') "
            "ON CONFLICT(meta_key) DO UPDATE SET meta_value = '1'"
        )

    @staticmethod
    def _case_winner_score(name: str, usage_count: int, canonical_target: str = "") -> Tuple[int, int, int, int, str]:
        exact_rule = 1 if (canonical_target and name == canonical_target) else 0
        has_upper = 1 if any(ch.isupper() for ch in name) else 0
        upper_cnt = sum(1 for ch in name if ch.isupper())
        return (exact_rule, has_upper, int(usage_count or 0), upper_cnt, name)

    def _deduplicate_catalogs_case_insensitive_locked(
        self,
        conn: sqlite3.Connection,
        rules: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Merges any rows in catalog_orgs, catalog_models, and catalog_devices that differ ONLY in letter case
        (e.g. '85A' + '85a', 'ML2850' + 'ml2850', 'Поликлиника' + 'поликлиника').
        """
        eff_rules = rules if isinstance(rules, dict) else self._load_catalog_rules_locked(conn)
        org_ren = dict(eff_rules.get("org_renames") or {})
        mod_ren = dict(eff_rules.get("model_renames") or {})
        changed = False

        # 1. catalog_orgs
        dup_orgs = conn.execute(
            "SELECT org_lower FROM catalog_orgs GROUP BY org_lower HAVING COUNT(*) > 1"
        ).fetchall()
        for dr in dup_orgs:
            ol = str(dr["org_lower"] or "")
            rows = conn.execute(
                "SELECT org, usage_count FROM catalog_orgs WHERE org_lower = ?",
                (ol,),
            ).fetchall()
            if len(rows) < 2:
                continue
            canon = _resolve_canonical_name(str(rows[0]["org"] or ""), org_ren) if ol in org_ren else ""
            winner_row = max(
                rows,
                key=lambda r: self._case_winner_score(str(r["org"] or ""), int(r["usage_count"] or 0), canon),
            )
            win_name = canon if (canon and canon.lower() == ol) else str(winner_row["org"] or "")
            max_cnt = max(1, max(int(r["usage_count"] or 0) for r in rows))
            conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ?", (ol,))
            if win_name and not is_individual_client(win_name):
                conn.execute(
                    "INSERT INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, ?)",
                    (win_name, win_name.lower(), max_cnt),
                )
            changed = True

        # 2. catalog_models
        dup_mods = conn.execute(
            "SELECT model_lower FROM catalog_models GROUP BY model_lower HAVING COUNT(*) > 1"
        ).fetchall()
        for dr in dup_mods:
            ml = str(dr["model_lower"] or "")
            rows = conn.execute(
                "SELECT model, is_inkjet, usage_count FROM catalog_models WHERE model_lower = ?",
                (ml,),
            ).fetchall()
            if len(rows) < 2:
                continue
            canon = _resolve_canonical_name(str(rows[0]["model"] or ""), mod_ren) if ml in mod_ren else ""
            winner_row = max(
                rows,
                key=lambda r: self._case_winner_score(str(r["model"] or ""), int(r["usage_count"] or 0), canon),
            )
            win_name = canon if (canon and canon.lower() == ml) else str(winner_row["model"] or "")
            win_ink = int(winner_row["is_inkjet"] or 0)
            max_cnt = max(1, max(int(r["usage_count"] or 0) for r in rows))
            conn.execute("DELETE FROM catalog_models WHERE model_lower = ?", (ml,))
            if win_name:
                conn.execute(
                    "INSERT INTO catalog_models (model, model_lower, is_inkjet, usage_count) VALUES (?, ?, ?, ?)",
                    (win_name, win_name.lower(), win_ink, max_cnt),
                )
            changed = True

        # 3. catalog_devices
        dup_devs = conn.execute(
            "SELECT device_lower FROM catalog_devices GROUP BY device_lower HAVING COUNT(*) > 1"
        ).fetchall()
        for dr in dup_devs:
            dl = str(dr["device_lower"] or "")
            rows = conn.execute(
                "SELECT device, usage_count FROM catalog_devices WHERE device_lower = ?",
                (dl,),
            ).fetchall()
            if len(rows) < 2:
                continue
            winner_row = max(
                rows,
                key=lambda r: self._case_winner_score(str(r["device"] or ""), int(r["usage_count"] or 0), ""),
            )
            win_name = str(winner_row["device"] or "")
            max_cnt = max(1, max(int(r["usage_count"] or 0) for r in rows))
            conn.execute("DELETE FROM catalog_devices WHERE device_lower = ?", (dl,))
            if win_name:
                conn.execute(
                    "INSERT INTO catalog_devices (device, device_lower, usage_count) VALUES (?, ?, ?)",
                    (win_name, win_name.lower(), max_cnt),
                )
            changed = True

        return changed

    def _upsert_catalog_org_locked(
        self,
        conn: sqlite3.Connection,
        org: str,
        add_count: int = 0,
        overwrite_case: bool = False,
    ) -> None:
        val = str(org or "").strip()
        if not val or is_individual_client(val):
            return
        ol = val.lower()
        row = conn.execute("SELECT org, usage_count FROM catalog_orgs WHERE org_lower = ? LIMIT 1", (ol,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, ?)",
                (val, ol, max(1, int(add_count or 1))),
            )
            return
        cur_name = str(row["org"] or "")
        cur_cnt = int(row["usage_count"] or 0)
        new_cnt = max(1, cur_cnt + int(add_count or 0))
        if overwrite_case and cur_name != val:
            conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ?", (ol,))
            conn.execute(
                "INSERT INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, ?)",
                (val, ol, new_cnt),
            )
        elif add_count:
            conn.execute("UPDATE catalog_orgs SET usage_count = ? WHERE org_lower = ?", (new_cnt, ol))

    def _upsert_catalog_model_locked(
        self,
        conn: sqlite3.Connection,
        model: str,
        is_inkjet: Optional[int] = None,
        add_count: int = 0,
        overwrite_case: bool = False,
        update_inkjet: bool = False,
    ) -> None:
        val = str(model or "").strip()
        if not val:
            return
        ml = val.lower()
        row = conn.execute(
            "SELECT model, is_inkjet, usage_count FROM catalog_models WHERE model_lower = ? LIMIT 1",
            (ml,),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO catalog_models (model, model_lower, is_inkjet, usage_count) VALUES (?, ?, ?, ?)",
                (val, ml, int(is_inkjet or 0), max(1, int(add_count or 1))),
            )
            return
        cur_name = str(row["model"] or "")
        cur_ink = int(row["is_inkjet"] or 0)
        cur_cnt = int(row["usage_count"] or 0)
        new_ink = int(is_inkjet) if (update_inkjet and is_inkjet is not None) else cur_ink
        new_cnt = max(1, cur_cnt + int(add_count or 0))
        if overwrite_case and cur_name != val:
            conn.execute("DELETE FROM catalog_models WHERE model_lower = ?", (ml,))
            conn.execute(
                "INSERT INTO catalog_models (model, model_lower, is_inkjet, usage_count) VALUES (?, ?, ?, ?)",
                (val, ml, new_ink, new_cnt),
            )
        elif (update_inkjet and is_inkjet is not None and new_ink != cur_ink) or add_count:
            conn.execute(
                "UPDATE catalog_models SET is_inkjet = ?, usage_count = ? WHERE model_lower = ?",
                (new_ink, new_cnt, ml),
            )

    def _upsert_catalog_device_locked(
        self,
        conn: sqlite3.Connection,
        device: str,
        add_count: int = 0,
        overwrite_case: bool = False,
    ) -> None:
        val = str(device or "").strip()
        if not val:
            return
        dl = val.lower()
        row = conn.execute("SELECT device, usage_count FROM catalog_devices WHERE device_lower = ? LIMIT 1", (dl,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO catalog_devices (device, device_lower, usage_count) VALUES (?, ?, ?)",
                (val, dl, max(1, int(add_count or 1))),
            )
            return
        cur_name = str(row["device"] or "")
        cur_cnt = int(row["usage_count"] or 0)
        new_cnt = max(1, cur_cnt + int(add_count or 0))
        if overwrite_case and cur_name != val:
            conn.execute("DELETE FROM catalog_devices WHERE device_lower = ?", (dl,))
            conn.execute(
                "INSERT INTO catalog_devices (device, device_lower, usage_count) VALUES (?, ?, ?)",
                (val, dl, new_cnt),
            )
        elif add_count:
            conn.execute("UPDATE catalog_devices SET usage_count = ? WHERE device_lower = ?", (new_cnt, dl))

    def _apply_catalog_renames_to_records_locked(
        self,
        conn: sqlite3.Connection,
        org_ren: Dict[str, str],
        mod_ren: Dict[str, str],
    ) -> None:
        """
        Retroactively normalizes merged client & cartridge names (including case-only renames like '85a' -> '85A')
        in local cache tables without touching Google Sheets, so search and reports unify all merged records.
        """
        if org_ren:
            by_target: Dict[str, List[str]] = {}
            case_only_orgs: List[Tuple[str, str]] = []
            for old_l in list(org_ren.keys()):
                tgt = _resolve_canonical_name(old_l, org_ren)
                if not tgt:
                    continue
                if old_l != tgt.lower():
                    by_target.setdefault(tgt, []).append(old_l)
                else:
                    case_only_orgs.append((tgt, old_l))
            for tgt, src_lows in by_target.items():
                tgt_low = tgt.lower()
                for i in range(0, len(src_lows), 200):
                    chunk = src_lows[i : i + 200]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"UPDATE records SET org = ?, org_lower = ? WHERE org_lower IN ({ph})",
                        [tgt, tgt_low] + chunk,
                    )
                    conn.execute(
                        f"UPDATE printer_records SET client = ?, client_lower = ? WHERE client_lower IN ({ph})",
                        [tgt, tgt_low] + chunk,
                    )
                    conn.execute(
                        f"UPDATE computer_records SET client = ?, client_lower = ? WHERE client_lower IN ({ph})",
                        [tgt, tgt_low] + chunk,
                    )
                    conn.execute(
                        f"UPDATE typo_orders SET client = ? WHERE LOWER(client) IN ({ph})",
                        [tgt] + chunk,
                    )
            for tgt, low in case_only_orgs:
                conn.execute("UPDATE records SET org = ? WHERE org_lower = ? AND org != ?", (tgt, low, tgt))
                conn.execute("UPDATE printer_records SET client = ? WHERE client_lower = ? AND client != ?", (tgt, low, tgt))
                conn.execute("UPDATE computer_records SET client = ? WHERE client_lower = ? AND client != ?", (tgt, low, tgt))
                conn.execute("UPDATE typo_orders SET client = ? WHERE LOWER(client) = ? AND client != ?", (tgt, low, tgt))
        if mod_ren:
            by_target_m: Dict[str, List[str]] = {}
            case_only_mods: List[Tuple[str, str]] = []
            for old_l in list(mod_ren.keys()):
                tgt = _resolve_canonical_name(old_l, mod_ren)
                if not tgt:
                    continue
                if old_l != tgt.lower():
                    by_target_m.setdefault(tgt, []).append(old_l)
                else:
                    case_only_mods.append((tgt, old_l))
            for tgt, src_lows in by_target_m.items():
                tgt_low = tgt.lower()
                for i in range(0, len(src_lows), 200):
                    chunk = src_lows[i : i + 200]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"UPDATE records SET cartridge = ?, cartridge_lower = ? WHERE cartridge_lower IN ({ph})",
                        [tgt, tgt_low] + chunk,
                    )
            for tgt, low in case_only_mods:
                conn.execute("UPDATE records SET cartridge = ? WHERE cartridge_lower = ? AND cartridge != ?", (tgt, low, tgt))

    def _expand_query_aliases_locked(
        self,
        conn: sqlite3.Connection,
        q_lower: str,
        include_models: bool = True,
    ) -> List[str]:
        """
        Returns [q_lower] plus any canonical target names whose old aliases match `q_lower`
        (and vice versa), so searching by either canonical or old name finds all linked records.
        """
        terms = [q_lower]
        if not q_lower or len(q_lower) < 2:
            return terms
        rules = self._load_catalog_rules_locked(conn)
        maps_to_check = [rules.get("org_renames") or {}]
        if include_models:
            maps_to_check.append(rules.get("model_renames") or {})
        seen = {q_lower}
        for rmap in maps_to_check:
            if not isinstance(rmap, dict):
                continue
            for old_l, tgt_raw in rmap.items():
                ol = str(old_l or "").strip().lower()
                tgt = _resolve_canonical_name(str(tgt_raw or ""), rmap).lower()
                if not ol or not tgt:
                    continue
                if q_lower in ol and tgt not in seen:
                    seen.add(tgt)
                    terms.append(tgt)
                elif q_lower in tgt and ol not in seen:
                    seen.add(ol)
                    terms.append(ol)
                if len(terms) >= 12:
                    return terms
        return terms

    def _recalculate_catalog_counts(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            UPDATE catalog_orgs
            SET usage_count = COALESCE(
                (SELECT COUNT(*) FROM records WHERE records.org_lower = catalog_orgs.org_lower),
                1
            )
            """
        )
        conn.execute(
            """
            UPDATE catalog_models
            SET usage_count = COALESCE(
                (SELECT COUNT(*) FROM records WHERE records.cartridge_lower = catalog_models.model_lower),
                1
            )
            """
        )

    @staticmethod
    def _pending_billed_overrides_locked(
        conn: sqlite3.Connection,
        op_type: str,
        table_name: str,
        file_id: str,
        sheet_name: str,
    ) -> Dict[int, int]:
        """Returns {row_num: 0|1} from queued set_*_billed ops so background sync never reverts unsent green marks."""
        overrides: Dict[int, int] = {}
        rows = conn.execute(
            """
            SELECT payload_json FROM pending_ops
            WHERE file_id = ? AND sheet_name = ? AND op_type = ?
            ORDER BY id ASC
            """,
            (file_id, sheet_name, op_type),
        ).fetchall()
        for op_row in rows:
            try:
                pl = json.loads(op_row["payload_json"] or "{}")
            except Exception:
                continue
            b_val = 1 if pl.get("billed") else 0
            for rn in (pl.get("row_nums") or []):
                try:
                    rn_i = int(rn)
                except (TypeError, ValueError):
                    continue
                if 2 <= rn_i < OFFLINE_ROW_BASE:
                    overrides[rn_i] = b_val
            rec_ids = [int(x) for x in (pl.get("record_ids") or []) if int(x or 0) > 0]
            if rec_ids and table_name in ("records", "printer_records", "computer_records"):
                ph = ",".join("?" for _ in rec_ids)
                for r_rec in conn.execute(
                    f"SELECT row_num FROM {table_name} WHERE id IN ({ph})",
                    rec_ids,
                ).fetchall():
                    rn_i = int(r_rec["row_num"] or 0)
                    if 2 <= rn_i < OFFLINE_ROW_BASE:
                        overrides[rn_i] = b_val
        return overrides

    def replace_sheet_records(
        self,
        file_id: str,
        file_name: str,
        sheet_name: str,
        is_archive: bool,
        records: List[Dict[str, Any]],
    ) -> int:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        rules = self.get_catalog_rules()
        org_ren = dict(rules.get("org_renames") or {})
        mod_ren = dict(rules.get("model_renames") or {})
        del_orgs = {str(x).strip().lower() for x in (rules.get("deleted_orgs") or []) if str(x).strip()}
        del_models = {str(x).strip().lower() for x in (rules.get("deleted_models") or []) if str(x).strip()}

        rows_to_insert = []
        org_counts: Counter = Counter()
        model_counts: Counter = Counter()
        model_inkjet: Dict[str, int] = {}

        for r in records:
            org_raw = str(r.get("org", "")).strip()
            org = org_raw if is_individual_client(org_raw) else _resolve_canonical_name(org_raw, org_ren)
            org_exp = r.get("org_explicit", -1)
            if isinstance(org_exp, bool):
                org_exp = 1 if org_exp else 0
            else:
                org_exp = int(org_exp) if org_exp in (-1, 0, 1) else -1

            cart = _resolve_canonical_name(str(r.get("cartridge", "")).strip(), mod_ren)
            num = str(r.get("number", "")).strip()
            work = str(r.get("work", "")).strip()
            master = str(r.get("master", "")).strip()
            date_str = normalize_date_str(str(r.get("date_str", "")))
            wear = int(r.get("wear") or 0)
            comment = str(r.get("comment", "")).strip()
            billed = 1 if r.get("billed") else 0
            details_json = str(r.get("details_json", "")).strip()
            row_num = int(r.get("row_num") or 0)

            rows_to_insert.append(
                (
                    file_id,
                    file_name,
                    sheet_name,
                    row_num,
                    1 if is_archive else 0,
                    org,
                    org.lower(),
                    org_exp,
                    cart,
                    cart.lower(),
                    num,
                    work,
                    work.lower(),
                    master,
                    date_str,
                    wear,
                    comment,
                    comment.lower(),
                    billed,
                    details_json,
                    0,
                )
            )
            if org and not is_individual_client(org) and org.lower() not in del_orgs:
                org_counts[org] += 1
            if cart and cart != "…" and cart.lower() not in del_models:
                model_counts[cart] += 1
                if r.get("is_inkjet") is True:
                    model_inkjet[cart] = 1
                elif num:
                    if model_inkjet.get(cart) != 1:
                        model_inkjet[cart] = 0
                elif cart not in model_inkjet:
                    model_inkjet[cart] = 0

        with self._connect() as conn:
            # Protect any row_num that currently has unsynced local edits or pending deletions
            # so an in-flight background sync NEVER duplicates or overwrites user edits!
            protected_rows = {
                int(row["row_num"])
                for row in conn.execute(
                    "SELECT row_num FROM records WHERE file_id = ? AND sheet_name = ? AND pending = 1 AND row_num >= 2 AND row_num < ?",
                    (file_id, sheet_name, OFFLINE_ROW_BASE),
                ).fetchall()
            }
            for op_row in conn.execute(
                "SELECT op_type, payload_json FROM pending_ops WHERE file_id = ? AND sheet_name = ? AND op_type IN ('edit_record', 'delete_record', 'insert_record_at')",
                (file_id, sheet_name),
            ).fetchall():
                try:
                    pl = json.loads(op_row["payload_json"] or "{}")
                    rn = int(pl.get("row_num") or pl.get("insert_row_num") or 0)
                    if 2 <= rn < OFFLINE_ROW_BASE:
                        protected_rows.add(rn)
                except Exception:
                    pass

            billed_ov = self._pending_billed_overrides_locked(conn, "set_billed", "records", file_id, sheet_name)
            filtered_rows = []
            for row_t in rows_to_insert:
                rn_t = int(row_t[3])
                if rn_t in protected_rows:
                    continue
                if rn_t in billed_ov and int(row_t[18]) != billed_ov[rn_t]:
                    row_l = list(row_t)
                    row_l[18] = billed_ov[rn_t]
                    row_t = tuple(row_l)
                filtered_rows.append(row_t)

            conn.execute(
                "DELETE FROM records WHERE file_id = ? AND sheet_name = ? AND pending = 0",
                (file_id, sheet_name),
            )
            if filtered_rows:
                conn.executemany(
                    """
                    INSERT INTO records (
                        file_id, file_name, sheet_name, row_num, is_archive,
                        org, org_lower, org_explicit, cartridge, cartridge_lower, number,
                        work, work_lower, master, date_str, wear,
                        comment, comment_lower, billed, details_json, pending
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    filtered_rows,
                )

            conn.execute(
                """
                INSERT INTO sync_meta (file_id, sheet_name, is_archive, row_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_id, sheet_name) DO UPDATE SET
                    is_archive = excluded.is_archive,
                    row_count = excluded.row_count,
                    updated_at = excluded.updated_at
                """,
                (file_id, sheet_name, 1 if is_archive else 0, len(rows_to_insert), now_str),
            )

            if org_counts:
                best_orgs: Dict[str, Tuple[str, int]] = {}
                for o, cnt in org_counts.items():
                    ol = o.lower()
                    if ol not in best_orgs:
                        best_orgs[ol] = (o, cnt)
                    else:
                        prev_o, prev_c = best_orgs[ol]
                        tot_c = prev_c + cnt
                        win_o = o if self._case_winner_score(o, cnt) > self._case_winner_score(prev_o, prev_c) else prev_o
                        best_orgs[ol] = (win_o, tot_c)
                conn.executemany(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, ?)",
                    [(o, ol, cnt) for ol, (o, cnt) in best_orgs.items()],
                )
            if model_counts:
                best_mods: Dict[str, Tuple[str, int, int]] = {}
                for m, cnt in model_counts.items():
                    ml = m.lower()
                    ink = int(model_inkjet.get(m, 0))
                    if ml not in best_mods:
                        best_mods[ml] = (m, ink, cnt)
                    else:
                        prev_m, prev_ink, prev_c = best_mods[ml]
                        tot_c = prev_c + cnt
                        if self._case_winner_score(m, cnt) > self._case_winner_score(prev_m, prev_c):
                            best_mods[ml] = (m, ink, tot_c)
                        else:
                            best_mods[ml] = (prev_m, prev_ink, tot_c)
                conn.executemany(
                    "INSERT OR IGNORE INTO catalog_models (model, model_lower, is_inkjet, usage_count) VALUES (?, ?, ?, ?)",
                    [(m, ml, ink, cnt) for ml, (m, ink, cnt) in best_mods.items()],
                )

            self._recalculate_catalog_counts(conn)

        return len(rows_to_insert)

    def insert_local_record(self, rec: Dict[str, Any], pending: bool = True) -> int:
        org = str(rec.get("org", "")).strip()
        org_exp = rec.get("org_explicit", -1)
        if isinstance(org_exp, bool):
            org_exp = 1 if org_exp else 0
        else:
            org_exp = int(org_exp) if org_exp in (-1, 0, 1) else -1

        cart = str(rec.get("cartridge", "")).strip()
        num = str(rec.get("number", "")).strip()
        work = str(rec.get("work", "")).strip()
        master = str(rec.get("master", "")).strip()
        date_str = normalize_date_str(str(rec.get("date_str", "")))
        wear = int(rec.get("wear") or 0)
        comment = str(rec.get("comment", "")).strip()
        billed = 1 if rec.get("billed") else 0
        details_json = str(rec.get("details_json", "")).strip()
        is_inkjet = 1 if rec.get("is_inkjet") else 0

        with self._connect() as conn:
            row_num = int(rec.get("row_num") or 0)
            if row_num <= 0:
                if pending:
                    max_off = conn.execute(
                        "SELECT COALESCE(MAX(row_num), ?) FROM records WHERE file_id = ? AND sheet_name = ? AND row_num >= ?",
                        (OFFLINE_ROW_BASE, rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = max(OFFLINE_ROW_BASE, int(max_off)) + 1
                else:
                    max_r = conn.execute(
                        "SELECT COALESCE(MAX(row_num), 1) FROM records WHERE file_id = ? AND sheet_name = ? AND row_num < ?",
                        (rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = int(max_r) + 1

            cur = conn.execute(
                """
                INSERT INTO records (
                    file_id, file_name, sheet_name, row_num, is_archive,
                    org, org_lower, org_explicit, cartridge, cartridge_lower, number,
                    work, work_lower, master, date_str, wear,
                    comment, comment_lower, billed, details_json, pending
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["file_id"],
                    rec["file_name"],
                    rec["sheet_name"],
                    row_num,
                    org,
                    org.lower(),
                    org_exp,
                    cart,
                    cart.lower(),
                    num,
                    work,
                    work.lower(),
                    master,
                    date_str,
                    wear,
                    comment,
                    comment.lower(),
                    billed,
                    details_json,
                    1 if pending else 0,
                ),
            )
            local_id = int(cur.lastrowid)

            if org and not is_individual_client(org):
                self._upsert_catalog_org_locked(conn, org, add_count=1, overwrite_case=False)
            if cart and cart != "…":
                self._upsert_catalog_model_locked(conn, cart, is_inkjet=is_inkjet, add_count=1, overwrite_case=False, update_inkjet=True)
            return local_id

    def insert_local_record_at_row(
        self,
        rec: Dict[str, Any],
        insert_row_num: int,
        pending: bool = True,
    ) -> int:
        target_rn = max(2, int(insert_row_num or 2))
        file_id = str(rec["file_id"])
        sheet_name = str(rec["sheet_name"])
        org = str(rec.get("org", "")).strip()
        org_exp = rec.get("org_explicit", 0)
        if isinstance(org_exp, bool):
            org_exp = 1 if org_exp else 0
        else:
            org_exp = int(org_exp) if org_exp in (-1, 0, 1) else 0

        cart = str(rec.get("cartridge", "")).strip()
        num = str(rec.get("number", "")).strip()
        work = str(rec.get("work", "")).strip()
        master = str(rec.get("master", "")).strip()
        date_str = normalize_date_str(str(rec.get("date_str", "")))
        wear = int(rec.get("wear") or 0)
        comment = str(rec.get("comment", "")).strip()
        billed = 1 if rec.get("billed") else 0
        details_json = str(rec.get("details_json", "")).strip()
        is_inkjet = 1 if rec.get("is_inkjet") else 0

        with self._connect() as conn:
            conn.execute(
                "UPDATE records SET row_num = row_num + 1 WHERE file_id = ? AND sheet_name = ? AND row_num >= ? AND row_num < ?",
                (file_id, sheet_name, target_rn, OFFLINE_ROW_BASE),
            )
            conn.execute(
                "UPDATE record_audit SET row_num = row_num + 1 WHERE file_id = ? AND sheet_name = ? AND row_num >= ? AND row_num < ?",
                (file_id, sheet_name, target_rn, OFFLINE_ROW_BASE),
            )

            cur = conn.execute(
                """
                INSERT INTO records (
                    file_id, file_name, sheet_name, row_num, is_archive,
                    org, org_lower, org_explicit, cartridge, cartridge_lower, number,
                    work, work_lower, master, date_str, wear,
                    comment, comment_lower, billed, details_json, pending
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    file_id,
                    rec["file_name"],
                    sheet_name,
                    target_rn,
                    org,
                    org.lower(),
                    org_exp,
                    cart,
                    cart.lower(),
                    num,
                    work,
                    work.lower(),
                    master,
                    date_str,
                    wear,
                    comment,
                    comment.lower(),
                    billed,
                    details_json,
                    1 if pending else 0,
                ),
            )
            local_id = int(cur.lastrowid)
            if cart and cart != "…":
                self._upsert_catalog_model_locked(
                    conn, cart, is_inkjet=is_inkjet, add_count=1, overwrite_case=False, update_inkjet=True
                )
            return local_id

    def get_synced_matching_row_nums(
        self,
        file_id: str,
        sheet_name: str,
        date_str: str,
        org: str,
        cartridge: str,
        number: str = "",
        master: str = "",
    ) -> set:
        dt = normalize_date_str(str(date_str or ""))
        cart_l = str(cartridge or "").strip().lower()
        num_s = str(number or "").strip()
        ms_l = str(master or "").strip().lower()
        want_fl = is_individual_client(org)
        org_l = str(org or "").strip().lower()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT row_num, org, master FROM records
                WHERE file_id = ? AND sheet_name = ? AND pending = 0 AND row_num >= 2 AND row_num < 1000000
                  AND date_str = ? AND cartridge_lower = ? AND number = ?
                """,
                (str(file_id or ""), str(sheet_name or ""), dt, cart_l, num_s),
            ).fetchall()
        matched = set()
        for r in rows:
            r_org = str(r["org"] or "").strip()
            if want_fl:
                if not is_individual_client(r_org):
                    continue
            elif r_org.lower() != org_l:
                continue
            if ms_l and str(r["master"] or "").strip().lower() != ms_l:
                continue
            matched.add(int(r["row_num"]))
        return matched

    def mark_record_synced(
        self,
        local_id: int,
        actual_row_num: int,
        file_id: str = "",
        sheet_name: str = "",
    ) -> None:
        with self._connect() as conn:
            updated = 0
            if local_id > 0:
                if actual_row_num > 0:
                    cur = conn.execute(
                        "UPDATE records SET row_num = ?, pending = 0 WHERE id = ?",
                        (actual_row_num, local_id),
                    )
                else:
                    cur = conn.execute("UPDATE records SET pending = 0 WHERE id = ?", (local_id,))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and actual_row_num >= 2:
                conn.execute(
                    "UPDATE records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(actual_row_num)),
                )

    def clear_record_pending(
        self,
        local_id: int = 0,
        file_id: str = "",
        sheet_name: str = "",
        row_num: int = 0,
    ) -> None:
        """Clears pending=1 on a record (e.g. after a skipped/rejected edit) so background sync can refresh it."""
        with self._connect() as conn:
            updated = 0
            if int(local_id or 0) > 0:
                cur = conn.execute("UPDATE records SET pending = 0 WHERE id = ?", (int(local_id),))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and 2 <= int(row_num or 0) < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(row_num)),
                )

    def get_record_by_id(self, record_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
            return dict(row) if row else None

    def resolve_record(
        self,
        record_id: int = 0,
        file_id: str = "",
        sheet_name: str = "",
        row_num: int = 0,
    ) -> Optional[Dict[str, Any]]:
        """Finds a record by local ID, falling back to (file_id, sheet_name, row_num) if sync rotated IDs."""
        with self._connect() as conn:
            if record_id and int(record_id) > 0:
                row = conn.execute("SELECT * FROM records WHERE id = ?", (int(record_id),)).fetchone()
                if row is not None:
                    return dict(row)
            if file_id and sheet_name and int(row_num or 0) >= 2:
                row = conn.execute(
                    """
                    SELECT * FROM records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC
                    LIMIT 1
                    """,
                    (file_id, sheet_name, int(row_num)),
                ).fetchone()
                if row is not None:
                    return dict(row)
        return None

    def get_last_sheet_record(self, file_id: str, sheet_name: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM records
                WHERE file_id = ? AND sheet_name = ?
                ORDER BY row_num DESC, id DESC
                LIMIT 1
                """,
                (file_id, sheet_name),
            ).fetchone()
            return dict(row) if row else None

    # ==================== RECOVERY JOURNAL & 30-DAY DELETED TRASH ====================
    @staticmethod
    def append_recovery_journal(kind: str, record: Dict[str, Any], action: str = "add") -> None:
        """Append-only local JSONL journal (never cleared by cloud sync)."""
        try:
            jpath = get_recovery_journal_path()
            clean_rec = {
                k: v
                for k, v in (record or {}).items()
                if not str(k).startswith("_") and isinstance(v, (str, int, float, bool, type(None)))
            }
            entry = {
                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "kind": str(kind or ""),
                "action": str(action or "add"),
                "data": clean_rec,
            }
            line = json.dumps(entry, ensure_ascii=False) + "\n"
            with open(jpath, "a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    @staticmethod
    def _format_trash_summary(kind: str, rec: Dict[str, Any]) -> str:
        if kind == "cartridge":
            org = str(rec.get("org") or "—").strip()
            cart = str(rec.get("cartridge") or "—").strip()
            num = str(rec.get("number") or "").strip()
            work = str(rec.get("work") or "").strip()
            dt = str(rec.get("date_str") or "").strip()
            n_part = f" №{num}" if num else ""
            return f"{org} | {cart}{n_part} | {work} ({dt})".strip()
        if kind == "printer":
            cl = str(rec.get("client") or "—").strip()
            dev = str(rec.get("device") or "—").strip()
            sn = str(rec.get("serial") or "").strip()
            wk = str(rec.get("work") or "").strip()
            dt = str(rec.get("date_str") or "").strip()
            s_part = f" S/n:{sn}" if sn else ""
            return f"{cl} | {dev}{s_part} | {wk} ({dt})".strip()
        cl = str(rec.get("client") or "—").strip()
        dev = str(rec.get("device") or rec.get("dev_type") or "—").strip()
        sn = str(rec.get("serial") or "").strip()
        wk = str(rec.get("work") or "").strip()
        dt = str(rec.get("date_str") or "").strip()
        s_part = f" S/n:{sn}" if sn else ""
        return f"{cl} | {dev}{s_part} | {wk} ({dt})".strip()

    @classmethod
    def _save_to_deleted_trash_locked(
        cls, conn: sqlite3.Connection, kind: str, rec: Dict[str, Any]
    ) -> None:
        if not rec:
            return
        clean = {k: v for k, v in rec.items() if not str(k).startswith("_")}
        now_s = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        conn.execute(
            """
            INSERT INTO deleted_trash (
                kind, file_id, file_name, sheet_name, row_num,
                summary, payload_json, deleted_at, deleted_ts, restored
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                str(kind),
                str(clean.get("file_id") or ""),
                str(clean.get("file_name") or ""),
                str(clean.get("sheet_name") or ""),
                int(clean.get("row_num") or 0),
                cls._format_trash_summary(kind, clean),
                json.dumps(clean, ensure_ascii=False),
                now_s,
                time.time(),
            ),
        )

    def get_deleted_trash(self, limit: int = 200, include_restored: bool = False) -> List[Dict[str, Any]]:
        where_sql = "" if include_restored else "WHERE restored = 0"
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM deleted_trash {where_sql} ORDER BY deleted_ts DESC, id DESC LIMIT ?",
                (max(1, int(limit or 200)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def count_deleted_trash(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM deleted_trash WHERE restored = 0").fetchone()
            return int(row[0] or 0) if row else 0

    def restore_deleted_trash_entry(self, trash_id: int) -> Optional[Dict[str, Any]]:
        """Restores a deleted Cartridge / Printer / Computer record back to local cache & queues cloud sync."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM deleted_trash WHERE id = ? AND restored = 0", (int(trash_id),)).fetchone()
            if row is None:
                return None
            item = dict(row)
        try:
            rec = json.loads(item.get("payload_json") or "{}")
        except Exception:
            return None
        if not isinstance(rec, dict) or not rec:
            return None

        kind = str(item.get("kind") or "")
        rec.pop("id", None)
        rec["row_num"] = 0
        fid = str(rec.get("file_id") or item.get("file_id") or "")
        fname = str(rec.get("file_name") or item.get("file_name") or "")
        sname = str(rec.get("sheet_name") or item.get("sheet_name") or "")
        rec["file_id"] = fid
        rec["file_name"] = fname
        rec["sheet_name"] = sname

        if kind == "cartridge":
            rec["org_explicit"] = 1
            lid = self.insert_local_record(rec, pending=True)
            if fid:
                self.enqueue_op("add_record", fid, fname, sname, lid, rec)
            self.append_recovery_journal("cartridge", rec, action="restore")
        elif kind == "printer":
            is_loc = (fid == "LOCAL_PRINTERS_TEST")
            lid = self.insert_local_printer_record(rec, pending=not is_loc)
            if fid and not is_loc:
                self.enqueue_op("add_printer_record", fid, fname, sname, lid, rec)
            self.append_recovery_journal("printer", rec, action="restore")
        elif kind == "computer":
            is_loc = (fid == "LOCAL_COMPUTERS_TEST")
            lid = self.insert_local_computer_record(rec, pending=not is_loc)
            if fid and not is_loc:
                self.enqueue_op("add_computer_record", fid, fname, sname, lid, rec)
            self.append_recovery_journal("computer", rec, action="restore")
        else:
            return None

        with self._connect() as conn:
            conn.execute("UPDATE deleted_trash SET restored = 1 WHERE id = ?", (int(trash_id),))
        return {"kind": kind, "local_id": lid, "file_id": fid, "sheet_name": sname, "record": rec}

    def delete_local_record(self, record_id: int, skip_trash: bool = False) -> Optional[Dict[str, Any]]:
        rec = self.get_record_by_id(record_id)
        if not rec:
            return None
        rn = int(rec.get("row_num") or 0)
        with self._connect() as conn:
            had_pending_create = conn.execute(
                "SELECT 1 FROM pending_ops WHERE local_record_id = ? AND op_type IN ('add_record', 'insert_record_at') LIMIT 1",
                (int(record_id),),
            ).fetchone()
            was_offline_only = bool(had_pending_create) or (rn >= OFFLINE_ROW_BASE) or (rn < 2)
            rec["_had_pending_create"] = bool(had_pending_create)
            rec["_was_offline_only"] = was_offline_only
            if not was_offline_only:
                first_edit = conn.execute(
                    """
                    SELECT payload_json FROM pending_ops
                    WHERE local_record_id = ? AND op_type = 'edit_record'
                    ORDER BY id ASC LIMIT 1
                    """,
                    (int(record_id),),
                ).fetchone()
                if first_edit is not None and first_edit["payload_json"]:
                    try:
                        pl_ed = json.loads(first_edit["payload_json"])
                        if isinstance(pl_ed, dict) and isinstance(pl_ed.get("expected"), dict) and pl_ed["expected"]:
                            rec["_cloud_expected"] = dict(pl_ed["expected"])
                    except Exception:
                        pass
            if not skip_trash:
                self._save_to_deleted_trash_locked(conn, "cartridge", rec)
            conn.execute("DELETE FROM records WHERE id = ?", (record_id,))
            # Synchronously shift lower in-sheet rows down by -1 so subsequent local edits/deletes hit exact positions!
            if 2 <= rn < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE records SET row_num = row_num - 1 WHERE file_id = ? AND sheet_name = ? AND row_num > ? AND row_num < ?",
                    (rec["file_id"], rec["sheet_name"], rn, OFFLINE_ROW_BASE),
                )
                conn.execute(
                    "UPDATE record_audit SET row_num = row_num - 1 WHERE file_id = ? AND sheet_name = ? AND row_num > ? AND row_num < ?",
                    (rec["file_id"], rec["sheet_name"], rn, OFFLINE_ROW_BASE),
                )
        return rec

    def update_record_local(self, record_id: int, updates: Dict[str, Any]) -> int:
        org = str(updates.get("org", "")).strip()
        cart = str(updates.get("cartridge", "")).strip()
        num = str(updates.get("number", "")).strip()
        work = str(updates.get("work", "")).strip()
        master = str(updates.get("master", "")).strip()
        date_str = normalize_date_str(str(updates.get("date_str", "")))
        wear = int(updates.get("wear") or 0)
        comment = str(updates.get("comment", "")).strip()
        details_json = str(updates.get("details_json", "")).strip()
        pending = 1 if updates.get("pending") else 0
        file_id = str(updates.get("file_id") or "").strip()
        sheet_name = str(updates.get("sheet_name") or "").strip()
        row_num = int(updates.get("row_num") or 0)

        has_org_exp = "org_explicit" in updates and updates.get("org_explicit") is not None
        org_exp_val = int(updates.get("org_explicit", -1)) if has_org_exp else None
        vals = (
            org,
            org.lower(),
            org_exp_val,
            cart,
            cart.lower(),
            num,
            work,
            work.lower(),
            master,
            date_str,
            wear,
            comment,
            comment.lower(),
            details_json,
            pending,
        )
        upd_sql = """
            UPDATE records SET
                org = ?, org_lower = ?,
                org_explicit = COALESCE(?, org_explicit),
                cartridge = ?, cartridge_lower = ?,
                number = ?, work = ?, work_lower = ?, master = ?, date_str = ?,
                wear = ?, comment = ?, comment_lower = ?, details_json = ?,
                pending = CASE WHEN pending = 1 THEN 1 ELSE ? END
            WHERE id = ?
        """
        matched_id = int(record_id or 0)
        with self._connect() as conn:
            updated = 0
            if matched_id > 0:
                cur = conn.execute(upd_sql, vals + (matched_id,))
                updated = cur.rowcount

            # Fallback if background sync rotated SQLite IDs while popup / Info dialog was open!
            if updated == 0 and file_id and sheet_name and row_num >= 2:
                row = conn.execute(
                    """
                    SELECT id FROM records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC
                    LIMIT 1
                    """,
                    (file_id, sheet_name, row_num),
                ).fetchone()
                if row is not None:
                    matched_id = int(row["id"])
                    conn.execute(upd_sql, vals + (matched_id,))

            if org and not is_individual_client(org):
                conn.execute(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, 1)",
                    (org, org.lower()),
                )
        return matched_id

    def set_records_billed_local(self, record_ids: List[int], billed: bool) -> None:
        if not record_ids:
            return
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in record_ids)
            conn.execute(
                f"UPDATE records SET billed = ? WHERE id IN ({placeholders})",
                [1 if billed else 0] + list(record_ids),
            )

    def enqueue_op(
        self,
        op_type: str,
        file_id: str,
        file_name: str,
        sheet_name: str,
        local_record_id: int,
        payload: Dict[str, Any],
    ) -> int:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    op_type,
                    file_id,
                    file_name,
                    sheet_name,
                    int(local_record_id or 0),
                    json.dumps(payload, ensure_ascii=False),
                    now_str,
                ),
            )
            return int(cur.lastrowid)

    def mark_add_in_flight(self, local_record_id: int) -> None:
        if int(local_record_id or 0) > 0:
            self._in_flight_add_ids.add(int(local_record_id))

    def clear_add_in_flight(self, local_record_id: int) -> None:
        self._in_flight_add_ids.discard(int(local_record_id or 0))

    def update_pending_add_payload(self, local_record_id: int, new_payload: Dict[str, Any]) -> bool:
        rid = int(local_record_id or 0)
        if rid <= 0 or rid in self._in_flight_add_ids:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, op_type, payload_json FROM pending_ops
                WHERE local_record_id = ? AND op_type IN ('add_record', 'insert_record_at')
                ORDER BY id DESC LIMIT 1
                """,
                (rid,),
            ).fetchone()
            if not row:
                return False
            merged = dict(new_payload)
            if row["op_type"] == "insert_record_at":
                try:
                    old_pl = json.loads(row["payload_json"] or "{}")
                    if old_pl.get("insert_row_num") and not merged.get("insert_row_num"):
                        merged["insert_row_num"] = int(old_pl["insert_row_num"])
                except Exception:
                    pass
            conn.execute(
                "UPDATE pending_ops SET payload_json = ? WHERE id = ?",
                (json.dumps(merged, ensure_ascii=False), row["id"]),
            )
            return True

    def get_max_row_num(self, table_name: str, file_id: str, sheet_name: str) -> int:
        if table_name not in ("records", "printer_records", "computer_records"):
            return 0
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT COALESCE(MAX(row_num), 0) AS mx FROM {table_name} WHERE file_id = ? AND sheet_name = ? AND row_num < ?",
                (str(file_id or ""), str(sheet_name or ""), OFFLINE_ROW_BASE),
            ).fetchone()
            return int(row["mx"] or 0) if row else 0

    def get_billed_row_nums(self, table_name: str, file_id: str, sheet_name: str) -> set:
        if table_name not in ("records", "printer_records", "computer_records"):
            return set()
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT row_num FROM {table_name} WHERE file_id = ? AND sheet_name = ? AND billed = 1 AND row_num >= 2 AND row_num < {OFFLINE_ROW_BASE}",
                (str(file_id or ""), str(sheet_name or "")),
            ).fetchall()
            return {int(r["row_num"]) for r in rows}

    def _load_unfinished_marks_if_needed(self) -> None:
        if self._unfinished_marks_cache is not None:
            return
        raw = self.get_meta("unfinished_tech_marks", "")
        marks: set = set()
        ts_val = 0.0
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    ts_val = float(parsed.get("ts") or 0.0)
                    for k in parsed.get("marks") or []:
                        ks = str(k or "").strip()
                        if ks:
                            marks.add(ks)
                elif isinstance(parsed, list):
                    for k in parsed:
                        ks = str(k or "").strip()
                        if ks:
                            marks.add(ks)
            except Exception:
                pass
        self._unfinished_marks_cache = marks
        self._unfinished_marks_ts = ts_val

    def get_unfinished_tech_marks(self) -> set:
        self._load_unfinished_marks_if_needed()
        return set(self._unfinished_marks_cache or ())

    def get_unfinished_tech_marks_payload(self) -> Dict[str, Any]:
        self._load_unfinished_marks_if_needed()
        return {
            "ts": float(self._unfinished_marks_ts or 0.0),
            "marks": sorted(self._unfinished_marks_cache or ()),
        }

    def set_unfinished_tech_marks(self, keys: List[str], marked: bool) -> Dict[str, Any]:
        import time as _t
        self._load_unfinished_marks_if_needed()
        cur = set(self._unfinished_marks_cache or ())
        for k in keys or []:
            ks = str(k or "").strip()
            if not ks:
                continue
            if marked:
                cur.add(ks)
            else:
                cur.discard(ks)
        ts_now = max(_t.time(), float(self._unfinished_marks_ts or 0.0) + 0.001)
        self._unfinished_marks_cache = cur
        self._unfinished_marks_ts = ts_now
        payload = {"ts": ts_now, "marks": sorted(cur)}
        self.set_meta("unfinished_tech_marks", json.dumps(payload, ensure_ascii=False))
        return payload

    def merge_remote_unfinished_tech_marks(self, payload: Any, force: bool = False) -> bool:
        if not isinstance(payload, dict):
            return False
        self._load_unfinished_marks_if_needed()
        rem_ts = float(payload.get("ts") or 0.0)
        if not force and rem_ts <= float(self._unfinished_marks_ts or 0.0) + 1e-6:
            return False
        new_set = {str(k or "").strip() for k in (payload.get("marks") or []) if str(k or "").strip()}
        changed = (new_set != (self._unfinished_marks_cache or set()))
        self._unfinished_marks_cache = new_set
        self._unfinished_marks_ts = rem_ts
        self.set_meta("unfinished_tech_marks", json.dumps({"ts": rem_ts, "marks": sorted(new_set)}, ensure_ascii=False))
        return changed

    def remove_pending_ops_for_record(self, local_record_id: int) -> int:
        if local_record_id <= 0:
            return 0
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM pending_ops WHERE local_record_id = ?", (local_record_id,))
            return int(cur.rowcount)

    def get_pending_ops(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM pending_ops ORDER BY id ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d["payload_json"])
                except Exception:
                    d["payload"] = {}
                out.append(d)
            return out

    def delete_pending_op(self, op_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE id = ?", (op_id,))

    def record_pending_op_failure(self, op_id: int, error_msg: str) -> int:
        with self._connect() as conn:
            conn.execute(
                "UPDATE pending_ops SET attempts = COALESCE(attempts, 0) + 1, last_error = ? WHERE id = ?",
                (str(error_msg or "")[:300], int(op_id)),
            )
            row = conn.execute("SELECT attempts FROM pending_ops WHERE id = ?", (int(op_id),)).fetchone()
            return int(row["attempts"]) if row is not None else 0

    def has_pending_ops_for_file(self, file_id: str) -> bool:
        with self._connect() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM pending_ops WHERE file_id = ?",
                (str(file_id or ""),),
            ).fetchone()[0]
            return int(cnt) > 0

    def count_sheet_records(self, file_id: str, sheet_name: str) -> int:
        with self._connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM records WHERE file_id = ? AND sheet_name = ?",
                    (file_id, sheet_name),
                ).fetchone()[0]
            )

    def count_pending_ops(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM pending_ops").fetchone()[0])

    def sync_archive_flags_for_active_sheets(
        self,
        active_cartridge_sheet: str = "",
        active_printer_sheet: str = "",
        active_computer_sheet: str = "",
        cartridge_file_ids: Optional[List[str]] = None,
        printer_file_id: str = "",
        computer_file_id: str = "",
    ) -> Dict[str, int]:
        """
        Ensures local SQLite `is_archive` flags on records, printer_records, computer_records, and sync_meta
        strictly match the current active sheets (e.g. after 2027 rollover, '2023' and 'Принтеры' become is_archive=1).
        """
        updated_cart = 0
        updated_prn = 0
        updated_comp = 0
        cart_sh = str(active_cartridge_sheet or "").strip()
        prn_sh = str(active_printer_sheet or "").strip()
        comp_sh = str(active_computer_sheet or "").strip()
        cart_ids = [str(f).strip() for f in (cartridge_file_ids or []) if str(f or "").strip()]
        prn_fid = str(printer_file_id or "").strip()
        comp_fid = str(computer_file_id or "").strip()

        with self._connect() as conn:
            if cart_sh:
                if cart_ids:
                    ph = ",".join("?" for _ in cart_ids)
                    cur1 = conn.execute(
                        f"UPDATE records SET is_archive = 1 WHERE file_id IN ({ph}) AND sheet_name != ? AND is_archive = 0",
                        cart_ids + [cart_sh],
                    )
                    cur2 = conn.execute(
                        f"UPDATE records SET is_archive = 0 WHERE file_id IN ({ph}) AND sheet_name = ? AND is_archive = 1",
                        cart_ids + [cart_sh],
                    )
                    conn.execute(
                        f"UPDATE sync_meta SET is_archive = 1 WHERE file_id IN ({ph}) AND sheet_name != ? AND is_archive = 0",
                        cart_ids + [cart_sh],
                    )
                    conn.execute(
                        f"UPDATE sync_meta SET is_archive = 0 WHERE file_id IN ({ph}) AND sheet_name = ? AND is_archive = 1",
                        cart_ids + [cart_sh],
                    )
                else:
                    cur1 = conn.execute(
                        "UPDATE records SET is_archive = 1 WHERE sheet_name != ? AND is_archive = 0",
                        (cart_sh,),
                    )
                    cur2 = conn.execute(
                        "UPDATE records SET is_archive = 0 WHERE sheet_name = ? AND is_archive = 1",
                        (cart_sh,),
                    )
                updated_cart = int(cur1.rowcount or 0) + int(cur2.rowcount or 0)

            if prn_sh and prn_fid != "LOCAL_PRINTERS_TEST":
                if prn_fid:
                    cur1 = conn.execute(
                        "UPDATE printer_records SET is_archive = 1 WHERE file_id = ? AND sheet_name != ? AND is_archive = 0",
                        (prn_fid, prn_sh),
                    )
                    cur2 = conn.execute(
                        "UPDATE printer_records SET is_archive = 0 WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                        (prn_fid, prn_sh),
                    )
                    conn.execute(
                        "UPDATE sync_meta SET is_archive = 1 WHERE file_id = ? AND sheet_name != ? AND is_archive = 0",
                        (prn_fid, prn_sh),
                    )
                    conn.execute(
                        "UPDATE sync_meta SET is_archive = 0 WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                        (prn_fid, prn_sh),
                    )
                else:
                    cur1 = conn.execute(
                        "UPDATE printer_records SET is_archive = 1 WHERE file_id != 'LOCAL_PRINTERS_TEST' AND sheet_name != ? AND is_archive = 0",
                        (prn_sh,),
                    )
                    cur2 = conn.execute(
                        "UPDATE printer_records SET is_archive = 0 WHERE file_id != 'LOCAL_PRINTERS_TEST' AND sheet_name = ? AND is_archive = 1",
                        (prn_sh,),
                    )
                updated_prn = int(cur1.rowcount or 0) + int(cur2.rowcount or 0)

            if comp_sh and comp_fid != "LOCAL_COMPUTERS_TEST":
                if comp_fid:
                    cur1 = conn.execute(
                        "UPDATE computer_records SET is_archive = 1 WHERE file_id = ? AND sheet_name != ? AND is_archive = 0",
                        (comp_fid, comp_sh),
                    )
                    cur2 = conn.execute(
                        "UPDATE computer_records SET is_archive = 0 WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                        (comp_fid, comp_sh),
                    )
                    conn.execute(
                        "UPDATE sync_meta SET is_archive = 1 WHERE file_id = ? AND sheet_name != ? AND is_archive = 0",
                        (comp_fid, comp_sh),
                    )
                    conn.execute(
                        "UPDATE sync_meta SET is_archive = 0 WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                        (comp_fid, comp_sh),
                    )
                else:
                    cur1 = conn.execute(
                        "UPDATE computer_records SET is_archive = 1 WHERE file_id != 'LOCAL_COMPUTERS_TEST' AND sheet_name != ? AND is_archive = 0",
                        (comp_sh,),
                    )
                    cur2 = conn.execute(
                        "UPDATE computer_records SET is_archive = 0 WHERE file_id != 'LOCAL_COMPUTERS_TEST' AND sheet_name = ? AND is_archive = 1",
                        (comp_sh,),
                    )
                updated_comp = int(cur1.rowcount or 0) + int(cur2.rowcount or 0)

        return {"cartridges": updated_cart, "printers": updated_prn, "computers": updated_comp}

    def is_archive_synced(self, file_id: str, sheet_name: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT row_count FROM sync_meta WHERE file_id = ? AND sheet_name = ? AND is_archive = 1",
                (file_id, sheet_name),
            ).fetchone()
            return row is not None and int(row["row_count"] or 0) > 0

    def get_distinct_sheets(self, file_id: str = "") -> List[str]:
        with self._connect() as conn:
            if file_id:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM records WHERE file_id = ? ORDER BY sheet_name DESC",
                    (file_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM records ORDER BY sheet_name DESC"
                ).fetchall()
            return [r["sheet_name"] for r in rows]

    def get_sheet_records(
        self,
        file_id: str,
        sheet_name: str,
        query: str = "",
        only_unbilled: bool = False,
        only_comments: bool = False,
        chronological: bool = True,
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        params: List[Any] = [file_id, sheet_name]
        where = "file_id = ? AND sheet_name = ?"
        if only_unbilled:
            where += " AND billed = 0"
        if only_comments:
            where += " AND comment != ''"
        if q:
            like = f"%{q}%"
            where += (
                " AND (number LIKE ? OR org_lower LIKE ? OR cartridge_lower LIKE ?"
                " OR work_lower LIKE ? OR comment_lower LIKE ? OR date_str LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        order_sql = "ORDER BY row_num ASC, id ASC" if chronological else "ORDER BY row_num DESC, id DESC"
        sql = f"SELECT * FROM records WHERE {where} {order_sql}"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def get_active_year_records_by_file(self, active_year: str) -> Dict[str, List[Dict[str, Any]]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM records
                WHERE sheet_name = ?
                ORDER BY file_name ASC, row_num ASC, id ASC
                """,
                (active_year,),
            ).fetchall()
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            d = dict(r)
            fname = d.get("file_name") or "Журнал"
            grouped.setdefault(fname, []).append(d)
        return grouped

    def search_records(
        self,
        query: str = "",
        file_id: str = "",
        sheet_name: str = "",
        only_comments: bool = False,
        only_unbilled: bool = False,
        limit: int = 1500,
    ) -> Tuple[List[Dict[str, Any]], int]:
        q = (query or "").strip()
        q_lower = q.lower()
        clauses = []
        params: List[Any] = []

        if file_id:
            clauses.append("file_id = ?")
            params.append(file_id)
        if sheet_name:
            clauses.append("sheet_name = ?")
            params.append(sheet_name)
        if only_comments:
            clauses.append("comment != ''")
        if only_unbilled:
            clauses.append("billed = 0")

        order_prefix = ""
        order_params: List[Any] = []
        with self._connect() as conn:
            if q_lower:
                q_terms = self._expand_query_aliases_locked(conn, q_lower, include_models=True)
                like = f"%{q_lower}%"
                or_parts = [
                    "number = ?",
                    "number LIKE ?",
                    "work_lower LIKE ?",
                    "comment_lower LIKE ?",
                    "date_str LIKE ?",
                ]
                q_params: List[Any] = [q, like, like, like, like]
                for qt in q_terms:
                    ql = f"%{qt}%"
                    or_parts.append("org_lower LIKE ?")
                    or_parts.append("cartridge_lower LIKE ?")
                    q_params.extend([ql, ql])
                clauses.append("(" + " OR ".join(or_parts) + ")")
                params.extend(q_params)
                if q.isdigit():
                    order_prefix = "CASE WHEN number = ? THEN 0 WHEN number LIKE ? THEN 1 ELSE 2 END, "
                    order_params = [q, f"{q}%"]

            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM records {where_sql}", params
            ).fetchone()["cnt"]

            date_sort_sql, date_cutoff = self._date_sort_sql_and_cutoff()
            sql = (
                f"SELECT * FROM records {where_sql} "
                f"ORDER BY {order_prefix}{date_sort_sql} DESC, is_archive ASC, row_num DESC, id DESC "
                f"LIMIT ?"
            )
            rows = [dict(r) for r in conn.execute(sql, params + order_params + [date_cutoff, limit]).fetchall()]
            rows.reverse()
            return rows, int(total)

    def find_today_records_by_number(
        self,
        number: str,
        date_str: str,
        exclude_id: int = 0,
    ) -> List[Dict[str, Any]]:
        num = (number or "").strip()
        dt = normalize_date_str(str(date_str or ""))
        if not num or not dt:
            return []
        with self._connect() as conn:
            if int(exclude_id or 0) > 0:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, org, cartridge, number, work, master, date_str
                    FROM records
                    WHERE number = ? AND date_str = ? AND id != ?
                    ORDER BY id DESC
                    LIMIT 10
                    """,
                    (num, dt, int(exclude_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, org, cartridge, number, work, master, date_str
                    FROM records
                    WHERE number = ? AND date_str = ?
                    ORDER BY id DESC
                    LIMIT 10
                    """,
                    (num, dt),
                ).fetchall()
            return [dict(r) for r in rows]

    def is_number_already_used(self, number: str) -> bool:
        num = (number or "").strip()
        if not num:
            return False
        with self._connect() as conn:
            r1 = conn.execute("SELECT 1 FROM records WHERE number = ? LIMIT 1", (num,)).fetchone()
            if r1 is not None:
                return True
            r2 = conn.execute("SELECT 1 FROM work_buffer_items WHERE number = ? LIMIT 1", (num,)).fetchone()
            return r2 is not None

    def find_history_by_number(self, number: str, limit: int = 30) -> List[Dict[str, Any]]:
        num = (number or "").strip()
        if not num:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM records
                WHERE number = ?
                ORDER BY is_archive ASC, sheet_name DESC, row_num DESC, id DESC
                LIMIT ?
                """,
                (num, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_all_orgs(self, by_frequency: bool = True) -> List[str]:
        order = "ORDER BY usage_count DESC, org_lower ASC" if by_frequency else "ORDER BY org_lower ASC"
        with self._connect() as conn:
            rows = conn.execute(f"SELECT org FROM catalog_orgs {order}").fetchall()
            return [r["org"] for r in rows if not is_individual_client(r["org"])]

    def upsert_org(self, org: str) -> None:
        val = (org or "").strip()
        if not val or is_individual_client(val):
            return
        prev_name = ""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT org FROM catalog_orgs WHERE org_lower = ? LIMIT 1",
                (val.lower(),),
            ).fetchone()
            if row is not None:
                prev_name = str(row["org"] or "")
            self._upsert_catalog_org_locked(conn, val, add_count=0, overwrite_case=True)
            if prev_name and prev_name != val:
                self._apply_catalog_renames_to_records_locked(conn, {prev_name.lower(): val}, {})
        if prev_name and prev_name != val:
            self.record_org_rule(rename_map={prev_name: val})

    def rename_org(self, old_org: str, new_org: str) -> None:
        new_clean = (new_org or "").strip()
        old_clean = (old_org or "").strip()
        if not new_clean:
            return
        with self._connect() as conn:
            row = conn.execute("SELECT usage_count FROM catalog_orgs WHERE org_lower = ?", (old_clean.lower(),)).fetchone()
            cnt = int(row["usage_count"]) if row else 1
            conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ?", (old_clean.lower(),))
            self._upsert_catalog_org_locked(conn, new_clean, add_count=cnt, overwrite_case=True)
            if old_clean != new_clean:
                self._apply_catalog_renames_to_records_locked(conn, {old_clean.lower(): new_clean}, {})
            self._recalculate_catalog_counts(conn)
        if old_clean != new_clean:
            self.record_org_rule(rename_map={old_clean: new_clean})

    def get_all_orgs_with_counts(self, by_frequency: bool = True) -> List[Tuple[str, int]]:
        order = "ORDER BY usage_count DESC, org_lower ASC" if by_frequency else "ORDER BY org_lower ASC"
        with self._connect() as conn:
            rows = conn.execute(f"SELECT org, usage_count FROM catalog_orgs {order}").fetchall()
            return [(r["org"], int(r["usage_count"] or 0)) for r in rows if not is_individual_client(r["org"])]

    def delete_org(self, org: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM catalog_orgs WHERE org = ?", (org,))
        self.record_org_rule(deleted=[org])

    def delete_orgs_batch(self, orgs: List[str]) -> int:
        clean = [str(o or "").strip() for o in (orgs or []) if str(o or "").strip()]
        if not clean:
            return 0
        with self._connect() as conn:
            for o in clean:
                conn.execute("DELETE FROM catalog_orgs WHERE org = ?", (o,))
        self.record_org_rule(deleted=clean)
        return len(clean)

    def merge_orgs_into(self, target_org: str, source_orgs: List[str]) -> int:
        target = str(target_org or "").strip()
        if not target or is_individual_client(target):
            return 0
        merged = 0
        with self._connect() as conn:
            total_add = 0
            for src in source_orgs or []:
                s_clean = str(src or "").strip()
                if not s_clean or s_clean == target:
                    continue
                row = conn.execute("SELECT usage_count FROM catalog_orgs WHERE org = ? OR org_lower = ?", (s_clean, s_clean.lower())).fetchone()
                if row is not None:
                    total_add += int(row["usage_count"] or 0)
                    conn.execute("DELETE FROM catalog_orgs WHERE org = ? OR (org_lower = ? AND org != ?)", (s_clean, s_clean.lower(), target))
                    merged += 1
            self._upsert_catalog_org_locked(conn, target, add_count=max(0, total_add), overwrite_case=True)
            # Also unify client name in local records so reports & statistics keep every single merged entry!
            src_lows = sorted({str(s or "").strip().lower() for s in (source_orgs or []) if str(s or "").strip() and str(s or "").strip() != target})
            if src_lows:
                ph = ",".join("?" for _ in src_lows)
                conn.execute(
                    f"UPDATE records SET org = ?, org_lower = ? WHERE org_lower IN ({ph})",
                    [target, target.lower()] + src_lows,
                )
                conn.execute(
                    f"UPDATE printer_records SET client = ?, client_lower = ? WHERE client_lower IN ({ph})",
                    [target, target.lower()] + src_lows,
                )
                conn.execute(
                    f"UPDATE computer_records SET client = ?, client_lower = ? WHERE client_lower IN ({ph})",
                    [target, target.lower()] + src_lows,
                )
                conn.execute(
                    f"UPDATE typo_orders SET client = ? WHERE LOWER(client) IN ({ph})",
                    [target] + src_lows,
                )
            self._recalculate_catalog_counts(conn)
        if merged > 0:
            self.record_org_rule(
                rename_map={
                    str(s).strip(): target
                    for s in (source_orgs or [])
                    if str(s or "").strip() and str(s or "").strip() != target
                }
            )
        return merged

    def get_all_models(self, by_frequency: bool = True) -> List[Tuple[str, int]]:
        order = "ORDER BY usage_count DESC, model_lower ASC" if by_frequency else "ORDER BY model_lower ASC"
        with self._connect() as conn:
            rows = conn.execute(f"SELECT model, is_inkjet FROM catalog_models {order}").fetchall()
            return [(r["model"], int(r["is_inkjet"])) for r in rows]

    def get_model_type(self, model: str) -> Optional[int]:
        key = (model or "").strip().lower()
        if not key:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT is_inkjet FROM catalog_models WHERE model_lower = ? LIMIT 1",
                (key,),
            ).fetchone()
            if row is not None:
                return int(row["is_inkjet"])
            hist = conn.execute(
                "SELECT number FROM records WHERE cartridge_lower = ? AND number != '' LIMIT 1",
                (key,),
            ).fetchone()
            if hist is not None:
                return 0
            return None

    def upsert_model(self, model: str, is_inkjet: bool) -> None:
        val = (model or "").strip()
        if not val:
            return
        prev_name = ""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT model FROM catalog_models WHERE model_lower = ? LIMIT 1",
                (val.lower(),),
            ).fetchone()
            if row is not None:
                prev_name = str(row["model"] or "")
            self._upsert_catalog_model_locked(
                conn,
                val,
                is_inkjet=(1 if is_inkjet else 0),
                add_count=0,
                overwrite_case=True,
                update_inkjet=True,
            )
            if prev_name and prev_name != val:
                self._apply_catalog_renames_to_records_locked(conn, {}, {prev_name.lower(): val})
        if prev_name and prev_name != val:
            self.record_model_rule(rename_map={prev_name: val})

    def rename_model(self, old_model: str, new_model: str, is_inkjet: bool) -> None:
        new_clean = (new_model or "").strip()
        old_clean = (old_model or "").strip()
        if not new_clean:
            return
        with self._connect() as conn:
            row = conn.execute("SELECT usage_count FROM catalog_models WHERE model_lower = ?", (old_clean.lower(),)).fetchone()
            cnt = int(row["usage_count"]) if row else 1
            conn.execute("DELETE FROM catalog_models WHERE model_lower = ?", (old_clean.lower(),))
            self._upsert_catalog_model_locked(
                conn,
                new_clean,
                is_inkjet=(1 if is_inkjet else 0),
                add_count=cnt,
                overwrite_case=True,
                update_inkjet=True,
            )
            if old_clean != new_clean:
                self._apply_catalog_renames_to_records_locked(conn, {}, {old_clean.lower(): new_clean})
            self._recalculate_catalog_counts(conn)
        if old_clean != new_clean:
            self.record_model_rule(rename_map={old_clean: new_clean})

    def get_all_models_with_counts(self, by_frequency: bool = True) -> List[Tuple[str, int, int]]:
        order = "ORDER BY usage_count DESC, model_lower ASC" if by_frequency else "ORDER BY model_lower ASC"
        with self._connect() as conn:
            rows = conn.execute(f"SELECT model, is_inkjet, usage_count FROM catalog_models {order}").fetchall()
            return [(r["model"], int(r["is_inkjet"] or 0), int(r["usage_count"] or 0)) for r in rows]

    def delete_model(self, model: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM catalog_models WHERE model = ?", (model,))
        self.record_model_rule(deleted=[model])

    def delete_models_batch(self, models: List[str]) -> int:
        clean = [str(m or "").strip() for m in (models or []) if str(m or "").strip()]
        if not clean:
            return 0
        with self._connect() as conn:
            for m in clean:
                conn.execute("DELETE FROM catalog_models WHERE model = ?", (m,))
        self.record_model_rule(deleted=clean)
        return len(clean)

    def merge_models_into(
        self,
        target_model: str,
        source_models: List[str],
        is_inkjet: Optional[bool] = None,
    ) -> int:
        target = str(target_model or "").strip()
        if not target:
            return 0
        merged = 0
        with self._connect() as conn:
            total_add = 0
            ink_val: Optional[int] = (1 if is_inkjet else 0) if is_inkjet is not None else None
            t_row = conn.execute("SELECT is_inkjet FROM catalog_models WHERE model = ?", (target,)).fetchone()
            if t_row is not None and ink_val is None:
                ink_val = int(t_row["is_inkjet"] or 0)

            for src in source_models or []:
                s_clean = str(src or "").strip()
                if not s_clean or s_clean == target:
                    continue
                row = conn.execute(
                    "SELECT is_inkjet, usage_count FROM catalog_models WHERE model = ? OR model_lower = ?",
                    (s_clean, s_clean.lower()),
                ).fetchone()
                if row is not None:
                    total_add += int(row["usage_count"] or 0)
                    if ink_val is None:
                        ink_val = int(row["is_inkjet"] or 0)
                    conn.execute("DELETE FROM catalog_models WHERE model = ? OR (model_lower = ? AND model != ?)", (s_clean, s_clean.lower(), target))
                    merged += 1

            self._upsert_catalog_model_locked(
                conn,
                target,
                is_inkjet=(int(ink_val) if ink_val is not None else 0),
                add_count=max(0, total_add),
                overwrite_case=True,
                update_inkjet=(ink_val is not None),
            )

            # Update local records so statistics and reports preserve exact total counts under target model!
            src_lows = sorted(
                {
                    str(s or "").strip().lower()
                    for s in (source_models or [])
                    if str(s or "").strip() and str(s or "").strip() != target
                }
            )
            if src_lows:
                ph = ",".join("?" for _ in src_lows)
                conn.execute(
                    f"UPDATE records SET cartridge = ?, cartridge_lower = ? WHERE cartridge_lower IN ({ph})",
                    [target, target.lower()] + src_lows,
                )
            self._recalculate_catalog_counts(conn)

        if merged > 0:
            self.record_model_rule(
                rename_map={
                    str(s).strip(): target
                    for s in (source_models or [])
                    if str(s or "").strip() and str(s or "").strip() != target
                }
            )
        return merged

    def get_tab_last_sync(self, tab_key: str) -> str:
        return self.get_meta(f"tab_sync:{str(tab_key or '').strip()}", "")

    def set_tab_last_sync(self, tab_key: str, ts_str: str) -> None:
        key = str(tab_key or "").strip()
        if key:
            self.set_meta(f"tab_sync:{key}", str(ts_str or ""))

    def get_stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM records WHERE is_archive = 0").fetchone()[0]
            archive = conn.execute("SELECT COUNT(*) FROM records WHERE is_archive = 1").fetchone()[0]
            pending = conn.execute("SELECT COUNT(*) FROM pending_ops").fetchone()[0]
            orgs = conn.execute("SELECT COUNT(*) FROM catalog_orgs").fetchone()[0]
            models = conn.execute("SELECT COUNT(*) FROM catalog_models").fetchone()[0]
            last_row = conn.execute(
                "SELECT updated_at FROM sync_meta ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            last_sync = last_row["updated_at"] if last_row else "ещё не синхронизировано"
            return {
                "total": int(total),
                "active": int(active),
                "archive": int(archive),
                "pending": int(pending),
                "orgs": int(orgs),
                "models": int(models),
                "last_sync": last_sync,
            }

    # ---- General Key-Value App Metadata ----
    def get_meta(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT meta_value FROM app_meta WHERE meta_key = ?",
                (str(key),),
            ).fetchone()
            return str(row[0]) if row is not None else default

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_meta (meta_key, meta_value) VALUES (?, ?) "
                "ON CONFLICT(meta_key) DO UPDATE SET meta_value = excluded.meta_value",
                (str(key), str(value)),
            )

    # ---- Price Catalog Management (Прайс) ----
    def count_price_items(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM price_items").fetchone()[0])

    def clear_pending_price_sync(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_price'")

    def ensure_default_price_seeded(self) -> bool:
        """Seeds or upgrades local price_items when PRICE_DATA_VERSION advances (local-only, no Drive sync)."""
        from app.price_data import DEFAULT_PRICE_ITEMS, PRICE_DATA_VERSION

        # Only seed built-in template when price table is completely empty; never discard pending price edits!
        if self.count_price_items() > 0:
            return False

        self.replace_all_price_items(DEFAULT_PRICE_ITEMS)
        self.set_meta("price_data_version", PRICE_DATA_VERSION)
        return True

    def get_price_items(self, category: str = "", brand: str = "", query: str = "") -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if category == "all_cartridges":
            clauses.append("category IN ('laser_mono', 'laser_color', 'inkjet')")
        elif category:
            clauses.append("category = ?")
            params.append(category)
        if brand:
            clauses.append("brand = ?")
            params.append(brand)
        q = (query or "").strip().lower()
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM price_items {where_sql} ORDER BY sort_order ASC, id ASC",
                params,
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if q:
                hay = " ".join(
                    [
                        str(d.get("brand") or ""),
                        str(d.get("cartridge") or ""),
                        str(d.get("printers") or ""),
                        str(d.get("construct_type") or ""),
                        str(d.get("note") or ""),
                    ]
                ).lower()
                if q not in hay:
                    continue
            out.append(d)
        return out

    def get_price_brands(self, category: str = "") -> List[str]:
        with self._connect() as conn:
            if category == "all_cartridges":
                rows = conn.execute(
                    """
                    SELECT brand, MIN(sort_order) AS ord
                    FROM price_items
                    WHERE category IN ('laser_mono', 'laser_color', 'inkjet') AND brand != ''
                    GROUP BY brand
                    ORDER BY ord ASC, brand ASC
                    """
                ).fetchall()
            elif category:
                rows = conn.execute(
                    """
                    SELECT brand, MIN(sort_order) AS ord
                    FROM price_items
                    WHERE category = ? AND brand != ''
                    GROUP BY brand
                    ORDER BY ord ASC, brand ASC
                    """,
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT brand, MIN(sort_order) AS ord
                    FROM price_items
                    WHERE brand != ''
                    GROUP BY brand
                    ORDER BY ord ASC, brand ASC
                    """
                ).fetchall()
        return [str(r["brand"]) for r in rows]

    def replace_all_price_items(self, items: List[Dict[str, Any]]) -> int:
        rows_data = []
        for idx, it in enumerate(items, start=1):
            repairs = it.get("repairs_json")
            if repairs is None:
                repairs = json.dumps(it.get("repairs") or {}, ensure_ascii=False)
            elif isinstance(repairs, dict):
                repairs = json.dumps(repairs, ensure_ascii=False)
            rows_data.append(
                (
                    str(it.get("category") or "laser_mono").strip(),
                    str(it.get("brand") or "Прочие").strip(),
                    str(it.get("cartridge") or "").strip(),
                    str(it.get("printers") or "").strip(),
                    str(it.get("construct_type") or "Всё-в-одном").strip(),
                    int(it.get("yield_pages") or 0),
                    str(it.get("volume_ml") or "").strip(),
                    int(it.get("refill_price") or 0),
                    int(it.get("refill_orig_price") or 0),
                    int(it.get("refill_cogs") or 0),
                    str(repairs),
                    1 if it.get("is_ours") else 0,
                    str(it.get("note") or "").strip(),
                    int(it.get("sort_order") or idx * 10),
                )
            )
        with self._connect() as conn:
            conn.execute("DELETE FROM price_items")
            if rows_data:
                conn.executemany(
                    """
                    INSERT INTO price_items (
                        category, brand, cartridge, printers, construct_type,
                        yield_pages, volume_ml, refill_price, refill_orig_price,
                        refill_cogs, repairs_json, is_ours, note, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_data,
                )
        return len(rows_data)

    def replace_all_price_items_if_clean(self, items: List[Dict[str, Any]]) -> Tuple[bool, int]:
        """
        Atomically replaces price_items ONLY if no local 'sync_price' edit is pending.
        Prevents in-flight background syncs from overwriting user edits!
        """
        rows_data = []
        for idx, it in enumerate(items, start=1):
            repairs = it.get("repairs_json")
            if repairs is None:
                repairs = json.dumps(it.get("repairs") or {}, ensure_ascii=False)
            elif isinstance(repairs, dict):
                repairs = json.dumps(repairs, ensure_ascii=False)
            rows_data.append(
                (
                    str(it.get("category") or "laser_mono").strip(),
                    str(it.get("brand") or "Прочие").strip(),
                    str(it.get("cartridge") or "").strip(),
                    str(it.get("printers") or "").strip(),
                    str(it.get("construct_type") or "Всё-в-одном").strip(),
                    int(it.get("yield_pages") or 0),
                    str(it.get("volume_ml") or "").strip(),
                    int(it.get("refill_price") or 0),
                    int(it.get("refill_orig_price") or 0),
                    int(it.get("refill_cogs") or 0),
                    str(repairs),
                    1 if it.get("is_ours") else 0,
                    str(it.get("note") or "").strip(),
                    int(it.get("sort_order") or idx * 10),
                )
            )
        with self._connect() as conn:
            pending_cnt = int(
                conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_price'").fetchone()[0]
            )
            if pending_cnt > 0:
                cur_cnt = int(conn.execute("SELECT COUNT(*) FROM price_items").fetchone()[0])
                return False, cur_cnt
            conn.execute("DELETE FROM price_items")
            if rows_data:
                conn.executemany(
                    """
                    INSERT INTO price_items (
                        category, brand, cartridge, printers, construct_type,
                        yield_pages, volume_ml, refill_price, refill_orig_price,
                        refill_cogs, repairs_json, is_ours, note, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_data,
                )
        return True, len(rows_data)

    def upsert_price_item(
        self,
        item: Dict[str, Any],
        orig_key: Optional[Tuple[str, str, str]] = None,
    ) -> int:
        item_id = int(item.get("id") or 0)
        repairs = item.get("repairs_json")
        if repairs is None:
            repairs = json.dumps(item.get("repairs") or {}, ensure_ascii=False)
        elif isinstance(repairs, dict):
            repairs = json.dumps(repairs, ensure_ascii=False)

        vals = (
            str(item.get("category") or "laser_mono").strip(),
            str(item.get("brand") or "Прочие").strip(),
            str(item.get("cartridge") or "").strip(),
            str(item.get("printers") or "").strip(),
            str(item.get("construct_type") or "Всё-в-одном").strip(),
            int(item.get("yield_pages") or 0),
            str(item.get("volume_ml") or "").strip(),
            int(item.get("refill_price") or 0),
            int(item.get("refill_orig_price") or 0),
            int(item.get("refill_cogs") or 0),
            str(repairs),
            1 if item.get("is_ours") else 0,
            str(item.get("note") or "").strip(),
        )
        update_sql = """
            UPDATE price_items SET
                category = ?, brand = ?, cartridge = ?, printers = ?, construct_type = ?,
                yield_pages = ?, volume_ml = ?, refill_price = ?, refill_orig_price = ?,
                refill_cogs = ?, repairs_json = ?, is_ours = ?, note = ?
            WHERE id = ?
        """
        with self._connect() as conn:
            if item_id > 0:
                cur = conn.execute(update_sql, vals + (item_id,))
                if cur.rowcount > 0:
                    return item_id

            # Fallback if background sync rotated SQLite row IDs: locate by original (category, brand, cartridge)
            lookup_keys = []
            if orig_key and orig_key[2]:
                lookup_keys.append(orig_key)
            if item_id > 0 and vals[2]:
                lookup_keys.append((vals[0], vals[1], vals[2]))

            for lk_cat, lk_brand, lk_cart in lookup_keys:
                row = conn.execute(
                    "SELECT id FROM price_items WHERE category = ? AND brand = ? AND cartridge = ? LIMIT 1",
                    (lk_cat, lk_brand, lk_cart),
                ).fetchone()
                if row is not None:
                    found_id = int(row["id"])
                    conn.execute(update_sql, vals + (found_id,))
                    return found_id

            max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM price_items").fetchone()[0]
            cur = conn.execute(
                """
                INSERT INTO price_items (
                    category, brand, cartridge, printers, construct_type,
                    yield_pages, volume_ml, refill_price, refill_orig_price,
                    refill_cogs, repairs_json, is_ours, note, sort_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                vals + (int(max_ord) + 10,),
            )
            return int(cur.lastrowid)

    def delete_price_item(
        self,
        item_id: int,
        orig_key: Optional[Tuple[str, str, str]] = None,
    ) -> None:
        with self._connect() as conn:
            deleted = 0
            if item_id > 0:
                cur = conn.execute("DELETE FROM price_items WHERE id = ?", (item_id,))
                deleted = cur.rowcount
            if deleted == 0 and orig_key and orig_key[2]:
                conn.execute(
                    "DELETE FROM price_items WHERE category = ? AND brand = ? AND cartridge = ?",
                    orig_key,
                )

    def replace_pending_price_sync(self, main_file_id: str, main_file_name: str) -> None:
        """Deduplicates offline 'sync_price' ops so only one full push waits in queue."""
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_price'")
            conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES ('sync_price', ?, ?, 'Прайс', 0, '{}', ?)
                """,
                (main_file_id, main_file_name, now_str),
            )

    def merge_missing_price_items(self, items: List[Dict[str, Any]]) -> int:
        """Inserts only items not yet present in price_items (matching by category + cartridge lower)."""
        added = 0
        with self._connect() as conn:
            existing = {
                (str(r["category"] or "").strip(), str(r["cartridge"] or "").strip().lower())
                for r in conn.execute("SELECT category, cartridge FROM price_items").fetchall()
            }
            max_ord = int(conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM price_items").fetchone()[0])
            rows_to_add = []
            for it in items:
                cat = str(it.get("category") or "laser_mono").strip()
                cart = str(it.get("cartridge") or "").strip()
                if not cart or (cat, cart.lower()) in existing:
                    continue
                existing.add((cat, cart.lower()))
                repairs = it.get("repairs_json")
                if repairs is None:
                    repairs = json.dumps(it.get("repairs") or {}, ensure_ascii=False)
                elif isinstance(repairs, dict):
                    repairs = json.dumps(repairs, ensure_ascii=False)
                max_ord += 10
                rows_to_add.append(
                    (
                        cat,
                        str(it.get("brand") or "Прочие").strip(),
                        cart,
                        str(it.get("printers") or "").strip(),
                        str(it.get("construct_type") or "Всё-в-одном").strip(),
                        int(it.get("yield_pages") or 0),
                        str(it.get("volume_ml") or "").strip(),
                        int(it.get("refill_price") or 0),
                        int(it.get("refill_orig_price") or 0),
                        int(it.get("refill_cogs") or 0),
                        str(repairs),
                        1 if it.get("is_ours") else 0,
                        str(it.get("note") or "").strip(),
                        max_ord,
                    )
                )
            if rows_to_add:
                conn.executemany(
                    """
                    INSERT INTO price_items (
                        category, brand, cartridge, printers, construct_type,
                        yield_pages, volume_ml, refill_price, refill_orig_price,
                        refill_cogs, repairs_json, is_ours, note, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_add,
                )
                added = len(rows_to_add)
        return added

    def has_pending_price_sync(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_price'").fetchone()[0]
            return int(cnt) > 0


    # ==================== RECORD AUDIT LOG (WHO CHANGED WHAT) ====================
    def add_audit_event(
        self,
        file_id: str,
        sheet_name: str,
        row_num: int,
        record_key: str,
        local_record_id: int,
        action: str,
        user_name: str,
        user_avatar: str,
        details: str = "",
        timestamp_str: str = "",
        event_uid: str = "",
    ) -> Dict[str, Any]:
        uid = (event_uid or "").strip() or uuid.uuid4().hex[:14]
        ts = (timestamp_str or "").strip() or datetime.now().strftime("%d.%m.%Y %H:%M")
        ev = {
            "event_uid": uid,
            "file_id": str(file_id or "").strip(),
            "sheet_name": str(sheet_name or "").strip(),
            "row_num": int(row_num or 0),
            "record_key": str(record_key or "").strip(),
            "local_record_id": int(local_record_id or 0),
            "action": str(action or "").strip(),
            "user_name": str(user_name or "").strip() or "Сотрудник",
            "user_avatar": str(user_avatar or "cap_master").strip() or "cap_master",
            "timestamp_str": ts,
            "details": str(details or "").strip(),
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO record_audit (
                    event_uid, file_id, sheet_name, row_num, record_key,
                    local_record_id, action, user_name, user_avatar, timestamp_str, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev["event_uid"],
                    ev["file_id"],
                    ev["sheet_name"],
                    ev["row_num"],
                    ev["record_key"],
                    ev["local_record_id"],
                    ev["action"],
                    ev["user_name"],
                    ev["user_avatar"],
                    ev["timestamp_str"],
                    ev["details"],
                ),
            )
        return ev

    def update_audit_row_num(self, local_record_id: int, row_num: int) -> None:
        if local_record_id <= 0 or not (2 <= int(row_num or 0) < OFFLINE_ROW_BASE):
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE record_audit SET row_num = ? WHERE local_record_id = ? AND (row_num <= 0 OR row_num >= ?)",
                (int(row_num), int(local_record_id), OFFLINE_ROW_BASE),
            )

    def merge_remote_audit_events(self, events: List[Dict[str, Any]]) -> int:
        if not events:
            return 0
        rows_data = []
        for ev in events:
            uid = str(ev.get("event_uid") or "").strip()
            if not uid:
                continue
            rows_data.append(
                (
                    uid,
                    str(ev.get("file_id") or "").strip(),
                    str(ev.get("sheet_name") or "").strip(),
                    int(ev.get("row_num") or 0),
                    str(ev.get("record_key") or "").strip(),
                    0,
                    str(ev.get("action") or "").strip(),
                    str(ev.get("user_name") or "").strip() or "Сотрудник",
                    str(ev.get("user_avatar") or "cap_master").strip() or "cap_master",
                    str(ev.get("timestamp_str") or "").strip(),
                    str(ev.get("details") or "").strip(),
                )
            )
        if not rows_data:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO record_audit (
                    event_uid, file_id, sheet_name, row_num, record_key,
                    local_record_id, action, user_name, user_avatar, timestamp_str, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_data,
            )
        return len(rows_data)

    def get_audit_for_record(self, rec: Dict[str, Any], limit: int = 8) -> List[Dict[str, Any]]:
        file_id = str(rec.get("file_id") or "").strip()
        sheet_name = str(rec.get("sheet_name") or "").strip()
        row_num = int(rec.get("row_num") or 0)
        local_id = int(rec.get("id") or 0)
        rec_key = make_audit_record_key(rec)

        clauses = []
        params: List[Any] = []
        if local_id > 0:
            clauses.append("local_record_id = ?")
            params.append(local_id)
        if file_id and sheet_name and row_num >= 2:
            clauses.append("(file_id = ? AND sheet_name = ? AND row_num = ?)")
            params.extend([file_id, sheet_name, row_num])
        if file_id and sheet_name and rec_key and rec_key != "|||":
            clauses.append("(file_id = ? AND sheet_name = ? AND record_key = ?)")
            params.extend([file_id, sheet_name, rec_key])

        if not clauses:
            return []

        sql = (
            "SELECT * FROM record_audit WHERE "
            + " OR ".join(clauses)
            + " ORDER BY id DESC LIMIT ?"
        )
        params.append(max(20, int(limit) * 3))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        def _audit_ts_key(item: Dict[str, Any]) -> Tuple[int, int, int, int, int, int, int]:
            ts = str(item.get("timestamp_str") or "").strip()
            for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
                try:
                    dt = datetime.strptime(ts, fmt)
                    return (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, int(item.get("id") or 0))
                except ValueError:
                    pass
            return (0, 0, 0, 0, 0, 0, int(item.get("id") or 0))

        rec_num_cmp = str(rec.get("number") or "").strip().lower()
        filtered_out: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if rec_num_cmp:
                rk_parts = str(item.get("record_key") or "").split("|")
                if len(rk_parts) >= 3:
                    ev_num = rk_parts[2].strip().lower()
                    if ev_num and ev_num != rec_num_cmp:
                        continue
            filtered_out.append(item)
        filtered_out.sort(key=_audit_ts_key, reverse=True)
        deduped: List[Dict[str, Any]] = []
        seen_sig = set()
        for item in filtered_out:
            sig = (
                str(item.get("action") or "").strip().lower(),
                str(item.get("user_name") or "").strip().lower(),
                str(item.get("timestamp_str") or "").strip()[:16],
                str(item.get("details") or "").strip().lower(),
            )
            if sig in seen_sig:
                continue
            seen_sig.add(sig)
            deduped.append(item)
            if len(deduped) >= int(limit):
                break
        return deduped


    # ==================== USER PROFILES REGISTRY (UNIQUE NAME & AVATAR) ====================
    def upsert_user_profile(
        self,
        user_id: str,
        user_name: str,
        user_avatar: str,
        updated_at: str = "",
    ) -> None:
        uid = (user_id or "").strip()
        if not uid:
            return
        ts = (updated_at or "").strip() or datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_profiles (user_id, user_name, user_avatar, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    user_name = excluded.user_name,
                    user_avatar = excluded.user_avatar,
                    updated_at = excluded.updated_at
                """,
                (uid, (user_name or "").strip(), (user_avatar or "cap_master").strip(), ts),
            )

    def merge_remote_profiles(self, profiles: List[Dict[str, Any]]) -> int:
        if not profiles:
            return 0
        rows_data = []
        for p in profiles:
            uid = str(p.get("user_id") or "").strip()
            if not uid:
                continue
            rows_data.append(
                (
                    uid,
                    str(p.get("user_name") or "").strip(),
                    str(p.get("user_avatar") or "cap_master").strip() or "cap_master",
                    str(p.get("updated_at") or "").strip(),
                )
            )
        if not rows_data:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO user_profiles (user_id, user_name, user_avatar, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    user_name = excluded.user_name,
                    user_avatar = excluded.user_avatar,
                    updated_at = excluded.updated_at
                """,
                rows_data,
            )
        return len(rows_data)

    def replace_remote_profiles(self, profiles: List[Dict[str, Any]], keep_user_id: str = "") -> int:
        """Replaces cached user_profiles with authoritative cloud _Профили rows (so deleted profiles vanish everywhere)."""
        rows_data = []
        keep_uid = (keep_user_id or "").strip()
        remote_uids = set()
        for p in (profiles or []):
            uid = str(p.get("user_id") or "").strip()
            if not uid:
                continue
            remote_uids.add(uid)
            rows_data.append(
                (
                    uid,
                    str(p.get("user_name") or "").strip(),
                    str(p.get("user_avatar") or "cap_master").strip() or "cap_master",
                    str(p.get("updated_at") or "").strip(),
                )
            )
        with self._connect() as conn:
            if remote_uids:
                placeholders = ",".join("?" for _ in remote_uids)
                params = list(remote_uids)
                if keep_uid:
                    conn.execute(
                        f"DELETE FROM user_profiles WHERE user_id NOT IN ({placeholders}) AND user_id != ?",
                        params + [keep_uid],
                    )
                else:
                    conn.execute(
                        f"DELETE FROM user_profiles WHERE user_id NOT IN ({placeholders})",
                        params,
                    )
                conn.executemany(
                    """
                    INSERT INTO user_profiles (user_id, user_name, user_avatar, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        user_name = excluded.user_name,
                        user_avatar = excluded.user_avatar,
                        updated_at = excluded.updated_at
                    """,
                    rows_data,
                )
            else:
                if keep_uid:
                    conn.execute("DELETE FROM user_profiles WHERE user_id != ?", (keep_uid,))
                else:
                    conn.execute("DELETE FROM user_profiles")
        return len(rows_data)

    def delete_user_profile(self, user_id: str) -> None:
        uid = (user_id or "").strip()
        if not uid:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM user_profiles WHERE user_id = ?", (uid,))

    def get_all_profiles(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM user_profiles ORDER BY user_name ASC").fetchall()
        return [dict(r) for r in rows]

    def get_other_profiles(self, exclude_user_id: str = "") -> List[Dict[str, Any]]:
        ex = (exclude_user_id or "").strip()
        with self._connect() as conn:
            if ex:
                rows = conn.execute(
                    "SELECT * FROM user_profiles WHERE user_id != ? ORDER BY user_name ASC",
                    (ex,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM user_profiles ORDER BY user_name ASC").fetchall()
        return [dict(r) for r in rows]

    # ==================== X-ARCADE OFFICE LEADERBOARD ====================
    def upsert_arcade_score(
        self,
        game_id: str,
        user_id: str,
        user_name: str,
        user_avatar: str,
        score: int,
        achieved_at: str = "",
    ) -> bool:
        """
        Stores a player's score if it beats their existing best for `game_id`.
        Returns True if this is a brand-new personal record (best_score strictly increased).
        """
        gid = str(game_id or "").strip().lower()
        uid = str(user_id or "").strip()
        sc = max(0, int(score or 0))
        if not gid or not uid or sc <= 0:
            return False
        uname = str(user_name or "Сотрудник").strip()[:40]
        uav = str(user_avatar or "cap_master").strip()[:40] or "cap_master"
        dt_s = str(achieved_at or "").strip() or datetime.now().strftime("%d.%m.%Y")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT best_score FROM arcade_scores WHERE game_id = ? AND user_id = ?",
                (gid, uid),
            ).fetchone()
            prev = int(row["best_score"]) if row is not None else 0
            if sc > prev:
                conn.execute(
                    """
                    INSERT INTO arcade_scores (game_id, user_id, user_name, user_avatar, best_score, achieved_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(game_id, user_id) DO UPDATE SET
                        user_name = excluded.user_name,
                        user_avatar = excluded.user_avatar,
                        best_score = excluded.best_score,
                        achieved_at = excluded.achieved_at
                    """,
                    (gid, uid, uname, uav, sc, dt_s),
                )
                return True
            if row is not None and uname:
                conn.execute(
                    "UPDATE arcade_scores SET user_name = ?, user_avatar = ? WHERE game_id = ? AND user_id = ?",
                    (uname, uav, gid, uid),
                )
            return False

    def merge_remote_arcade_scores(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        applied = 0
        with self._connect() as conn:
            for r in rows:
                gid = str(r.get("game_id") or "").strip().lower()
                uid = str(r.get("user_id") or "").strip()
                sc = max(0, int(r.get("best_score") or 0))
                if not gid or not uid or sc <= 0:
                    continue
                uname = str(r.get("user_name") or "Сотрудник").strip()[:40]
                uav = str(r.get("user_avatar") or "cap_master").strip()[:40] or "cap_master"
                dt_s = str(r.get("achieved_at") or "").strip()
                cur = conn.execute(
                    "SELECT best_score FROM arcade_scores WHERE game_id = ? AND user_id = ?",
                    (gid, uid),
                ).fetchone()
                prev = int(cur["best_score"]) if cur is not None else 0
                if sc > prev:
                    conn.execute(
                        """
                        INSERT INTO arcade_scores (game_id, user_id, user_name, user_avatar, best_score, achieved_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(game_id, user_id) DO UPDATE SET
                            user_name = excluded.user_name,
                            user_avatar = excluded.user_avatar,
                            best_score = excluded.best_score,
                            achieved_at = excluded.achieved_at
                        """,
                        (gid, uid, uname, uav, sc, dt_s),
                    )
                    applied += 1
        return applied

    def get_arcade_leaderboard(self, game_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        gid = str(game_id or "").strip().lower()
        if not gid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.game_id, a.user_id,
                       COALESCE(NULLIF(p.user_name, ''), a.user_name) AS user_name,
                       COALESCE(NULLIF(p.user_avatar, ''), a.user_avatar) AS user_avatar,
                       a.best_score, a.achieved_at
                FROM arcade_scores a
                LEFT JOIN user_profiles p ON p.user_id = a.user_id
                WHERE a.game_id = ? AND a.best_score > 0
                ORDER BY a.best_score DESC, a.achieved_at ASC, user_name ASC
                LIMIT ?
                """,
                (gid, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_arcade_best_score(self, game_id: str, user_id: str) -> int:
        gid = str(game_id or "").strip().lower()
        uid = str(user_id or "").strip()
        if not gid or not uid:
            return 0
        with self._connect() as conn:
            row = conn.execute(
                "SELECT best_score FROM arcade_scores WHERE game_id = ? AND user_id = ?",
                (gid, uid),
            ).fetchone()
        return int(row["best_score"]) if row is not None else 0

    # ==================== OFFICE LAN CHAT HISTORY ====================
    def add_chat_message(
        self,
        peer_uid: str,
        peer_name: str,
        peer_avatar: str,
        direction: str,
        kind: str = "text",
        text: str = "",
        file_name: str = "",
        file_path: str = "",
        file_size: int = 0,
        timestamp_str: str = "",
        is_read: bool = False,
        msg_uid: str = "",
    ) -> Dict[str, Any]:
        uid = (msg_uid or "").strip() or uuid.uuid4().hex[:16]
        ts = (timestamp_str or "").strip() or datetime.now().strftime("%d.%m.%Y %H:%M")
        msg = {
            "msg_uid": uid,
            "peer_uid": str(peer_uid or "").strip(),
            "peer_name": str(peer_name or "Сотрудник").strip(),
            "peer_avatar": str(peer_avatar or "cap_master").strip() or "cap_master",
            "direction": "out" if direction == "out" else "in",
            "kind": str(kind or "text").strip(),
            "text": str(text or ""),
            "file_name": str(file_name or ""),
            "file_path": str(file_path or ""),
            "file_size": int(file_size or 0),
            "timestamp_str": ts,
            "is_read": 1 if is_read else 0,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO chat_messages (
                    msg_uid, peer_uid, peer_name, peer_avatar, direction, kind,
                    text, file_name, file_path, file_size, timestamp_str, is_read
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg["msg_uid"],
                    msg["peer_uid"],
                    msg["peer_name"],
                    msg["peer_avatar"],
                    msg["direction"],
                    msg["kind"],
                    msg["text"],
                    msg["file_name"],
                    msg["file_path"],
                    msg["file_size"],
                    msg["timestamp_str"],
                    msg["is_read"],
                ),
            )
        return msg

    def get_chat_history(self, peer_uid: str, limit: int = 250) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM chat_messages
                    WHERE peer_uid = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (str(peer_uid or "").strip(), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_chat_read(self, peer_uid: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE chat_messages SET is_read = 1 WHERE peer_uid = ? AND direction = 'in' AND is_read = 0",
                (str(peer_uid or "").strip(),),
            )

    def update_chat_message_text(self, peer_uid: str, msg_uid: str, new_text: str) -> bool:
        puid = str(peer_uid or "").strip()
        muid = str(msg_uid or "").strip()
        if not puid or not muid:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE chat_messages SET text = ?, is_edited = 1 WHERE peer_uid = ? AND msg_uid = ?",
                (str(new_text or ""), puid, muid),
            )
            return int(cur.rowcount or 0) > 0

    def update_chat_peer_identity(self, peer_uid: str, peer_name: str, peer_avatar: str) -> None:
        puid = str(peer_uid or "").strip()
        pname = str(peer_name or "").strip()
        pav = str(peer_avatar or "").strip()
        if not puid or not pname:
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE chat_messages SET peer_name = ?, peer_avatar = ? WHERE peer_uid = ?",
                (pname, pav or "cap_master", puid),
            )

    def get_unread_counts(self) -> Dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT peer_uid, COUNT(*) AS cnt
                FROM chat_messages
                WHERE direction = 'in' AND is_read = 0
                GROUP BY peer_uid
                """
            ).fetchall()
        return {str(r["peer_uid"]): int(r["cnt"]) for r in rows if int(r["cnt"]) > 0}

    def get_unread_peers_info(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT peer_uid, peer_name, peer_avatar, COUNT(*) AS unread
                FROM chat_messages
                WHERE direction = 'in' AND is_read = 0
                GROUP BY peer_uid
                ORDER BY MAX(id) DESC
                """
            ).fetchall()
        return [
            {
                "uid": str(r["peer_uid"]),
                "name": str(r["peer_name"] or "Сотрудник"),
                "avatar": str(r["peer_avatar"] or "cap_master"),
                "unread": int(r["unread"]),
            }
            for r in rows
        ]

    def clear_chat_history(self, peer_uid: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM chat_messages WHERE peer_uid = ?", (str(peer_uid or "").strip(),))

    def get_chat_received_files(self, peer_uid: str) -> List[Dict[str, Any]]:
        """Returns incoming downloaded chat files for a peer (never touches outgoing original files)."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, file_name, file_path, file_size
                FROM chat_messages
                WHERE peer_uid = ? AND direction = 'in' AND file_path != ''
                ORDER BY id ASC
                """,
                (str(peer_uid or "").strip(),),
            ).fetchall()
            return [dict(r) for r in rows]

    def clear_chat_file_paths(self, msg_ids: List[int]) -> int:
        """Clears only file_path links after deleting local files while keeping full chat message history."""
        clean_ids = [int(i) for i in (msg_ids or []) if int(i) > 0]
        if not clean_ids:
            return 0
        with self._connect() as conn:
            for mid in clean_ids:
                conn.execute("UPDATE chat_messages SET file_path = '' WHERE id = ?", (mid,))
        return len(clean_ids)


    # ==================== TYPOGRAPHY SERVICES CATALOG ====================
    def count_typo_services(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM typo_services").fetchone()[0])

    def ensure_default_typo_services_seeded(self) -> bool:
        if self.count_typo_services() > 0:
            return False
        from app.typo_data import DEFAULT_TYPO_SERVICES

        self.replace_all_typo_services(DEFAULT_TYPO_SERVICES)
        return True

    def get_typo_services(self, category: str = "", query: str = "") -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if category and category != "Все":
            clauses.append("category = ?")
            params.append(category)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM typo_services {where_sql} ORDER BY sort_order ASC, id ASC",
                params,
            ).fetchall()
        q = (query or "").strip().lower()
        out = []
        for r in rows:
            d = dict(r)
            if q and q not in f"{d.get('category', '')} {d.get('name', '')}".lower():
                continue
            out.append(d)
        return out

    def get_typo_service_categories(self) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT category, MIN(sort_order) AS ord
                FROM typo_services
                WHERE category != ''
                GROUP BY category
                ORDER BY ord ASC, category ASC
                """
            ).fetchall()
        return [str(r["category"]) for r in rows]

    def replace_all_typo_services(self, items: List[Dict[str, Any]]) -> int:
        rows_data = []
        for idx, it in enumerate(items, start=1):
            nm = str(it.get("name") or "").strip()
            if not nm:
                continue
            rows_data.append(
                (
                    str(it.get("category") or "Печать документов").strip(),
                    nm,
                    str(it.get("unit") or "шт").strip() or "шт",
                    max(0, int(it.get("price") or 0)),
                    int(it.get("sort_order") or idx * 10),
                )
            )
        with self._connect() as conn:
            conn.execute("DELETE FROM typo_services")
            if rows_data:
                conn.executemany(
                    "INSERT INTO typo_services (category, name, unit, price, sort_order) VALUES (?, ?, ?, ?, ?)",
                    rows_data,
                )
        return len(rows_data)

    def replace_all_typo_services_if_clean(self, items: List[Dict[str, Any]]) -> Tuple[bool, int]:
        with self._connect() as conn:
            cnt = int(conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_typo_services'").fetchone()[0])
            if cnt > 0:
                return False, int(conn.execute("SELECT COUNT(*) FROM typo_services").fetchone()[0])
        return True, self.replace_all_typo_services(items)

    def upsert_typo_service(self, item: Dict[str, Any]) -> int:
        sid = int(item.get("id") or 0)
        cat = str(item.get("category") or "Печать документов").strip()
        name = str(item.get("name") or "").strip()
        unit = str(item.get("unit") or "шт").strip() or "шт"
        price = max(0, int(item.get("price") or 0))
        with self._connect() as conn:
            if sid > 0:
                cur = conn.execute(
                    "UPDATE typo_services SET category = ?, name = ?, unit = ?, price = ? WHERE id = ?",
                    (cat, name, unit, price, sid),
                )
                if cur.rowcount > 0:
                    return sid
            max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM typo_services").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO typo_services (category, name, unit, price, sort_order) VALUES (?, ?, ?, ?, ?)",
                (cat, name, unit, price, int(max_ord) + 10),
            )
            return int(cur.lastrowid)

    def delete_typo_service(self, svc_id: int) -> None:
        if svc_id <= 0:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM typo_services WHERE id = ?", (int(svc_id),))

    def replace_pending_typo_services_sync(self, main_file_id: str, main_file_name: str) -> None:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_typo_services'")
            conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES ('sync_typo_services', ?, ?, 'Типография_Услуги', 0, '{}', ?)
                """,
                (main_file_id, main_file_name, now_str),
            )

    def has_pending_typo_services_sync(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_typo_services'").fetchone()[0]
            return int(cnt) > 0

    # ==================== TYPOGRAPHY ORDERS (SPLIT-SCREEN QUEUE + LAN P2P) ====================
    def next_typo_order_num(self) -> int:
        with self._connect() as conn:
            max_n = conn.execute("SELECT COALESCE(MAX(order_num), 0) FROM typo_orders").fetchone()[0]
            return int(max_n) + 1

    @staticmethod
    def _merge_typo_files_preserving_local(
        incoming_files: List[Dict[str, Any]],
        existing_files: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        local_by_uid: Dict[str, str] = {}
        for ef in existing_files or []:
            fuid = str(ef.get("file_uid") or "").strip()
            lp = str(ef.get("local_path") or "").strip()
            if fuid and lp:
                local_by_uid[fuid] = lp

        merged: List[Dict[str, Any]] = []
        for inf in incoming_files or []:
            if not isinstance(inf, dict):
                continue
            item = dict(inf)
            fuid = str(item.get("file_uid") or "").strip()
            if not item.get("local_path") and fuid in local_by_uid:
                item["local_path"] = local_by_uid[fuid]
            merged.append(item)
        return merged

    def upsert_typo_order(self, order: Dict[str, Any], from_remote: bool = False) -> Dict[str, Any]:
        from app.typo_data import normalize_typo_status, parse_json_list

        uid = str(order.get("order_uid") or "").strip() or uuid.uuid4().hex[:14]
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
        now_ts = datetime.now().timestamp()

        with self._connect() as conn:
            existing_row = conn.execute("SELECT * FROM typo_orders WHERE order_uid = ?", (uid,)).fetchone()
            existing = dict(existing_row) if existing_row else None

            inc_ts = float(order.get("updated_ts") or now_ts)
            if from_remote and existing is not None:
                ex_ts = float(existing.get("updated_ts") or 0.0)
                # Ignore stale remote snapshot older than our local version
                if ex_ts > inc_ts + 0.5:
                    return existing

            items_list = parse_json_list(order.get("items") if "items" in order else order.get("items_json"))
            raw_files = parse_json_list(order.get("files") if "files" in order else order.get("files_json"))
            if from_remote:
                # Never trust a remote peer's local disk path; preserve only OUR own local_path!
                for rf in raw_files:
                    rf["local_path"] = ""
            ex_files = parse_json_list(existing.get("files_json")) if existing else []
            merged_files = self._merge_typo_files_preserving_local(raw_files, ex_files)
            history_list = parse_json_list(order.get("history") if "history" in order else order.get("history_json"))

            order_num = int(order.get("order_num") or (existing["order_num"] if existing else 0))
            if order_num <= 0:
                max_n = conn.execute("SELECT COALESCE(MAX(order_num), 0) FROM typo_orders").fetchone()[0]
                order_num = int(max_n) + 1

            status = normalize_typo_status(order.get("status") or (existing["status"] if existing else "new"))
            rec = {
                "order_uid": uid,
                "order_num": order_num,
                "client": str(order.get("client") or "").strip(),
                "phone": str(order.get("phone") or "").strip(),
                "urgent": 1 if order.get("urgent") else 0,
                "status": status,
                "items_json": json.dumps(items_list, ensure_ascii=False),
                "files_json": json.dumps(merged_files, ensure_ascii=False),
                "comment": str(order.get("comment") or "").strip(),
                "created_by_uid": str(order.get("created_by_uid") or (existing["created_by_uid"] if existing else "")).strip(),
                "created_by_name": str(order.get("created_by_name") or (existing["created_by_name"] if existing else "")).strip(),
                "created_by_avatar": str(order.get("created_by_avatar") or (existing["created_by_avatar"] if existing else "cap_master")).strip() or "cap_master",
                "created_at": str(order.get("created_at") or (existing["created_at"] if existing else now_str)).strip(),
                "updated_by_name": str(order.get("updated_by_name") or "").strip(),
                "updated_at": str(order.get("updated_at") or now_str).strip(),
                "updated_ts": inc_ts,
                "history_json": json.dumps(history_list, ensure_ascii=False),
                "deleted": 1 if order.get("deleted") else 0,
                "deadline_requested": str(
                    order["deadline_requested"] if "deadline_requested" in order else (existing["deadline_requested"] if existing else "")
                ).strip(),
                "deadline_agreed": str(
                    order["deadline_agreed"] if "deadline_agreed" in order else (existing["deadline_agreed"] if existing else "")
                ).strip(),
                "deadline_status": str(
                    order["deadline_status"] if "deadline_status" in order else (existing["deadline_status"] if existing else "")
                ).strip(),
                "deadline_by": str(
                    order["deadline_by"] if "deadline_by" in order else (existing["deadline_by"] if existing else "")
                ).strip(),
            }

            conn.execute(
                """
                INSERT INTO typo_orders (
                    order_uid, order_num, client, phone, urgent, status,
                    items_json, files_json, comment,
                    created_by_uid, created_by_name, created_by_avatar, created_at,
                    updated_by_name, updated_at, updated_ts, history_json, deleted,
                    deadline_requested, deadline_agreed, deadline_status, deadline_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(order_uid) DO UPDATE SET
                    order_num = excluded.order_num,
                    client = excluded.client,
                    phone = excluded.phone,
                    urgent = excluded.urgent,
                    status = excluded.status,
                    items_json = excluded.items_json,
                    files_json = excluded.files_json,
                    comment = excluded.comment,
                    created_by_uid = excluded.created_by_uid,
                    created_by_name = excluded.created_by_name,
                    created_by_avatar = excluded.created_by_avatar,
                    created_at = excluded.created_at,
                    updated_by_name = excluded.updated_by_name,
                    updated_at = excluded.updated_at,
                    updated_ts = excluded.updated_ts,
                    history_json = excluded.history_json,
                    deleted = excluded.deleted,
                    deadline_requested = excluded.deadline_requested,
                    deadline_agreed = excluded.deadline_agreed,
                    deadline_status = excluded.deadline_status,
                    deadline_by = excluded.deadline_by
                """,
                (
                    rec["order_uid"],
                    rec["order_num"],
                    rec["client"],
                    rec["phone"],
                    rec["urgent"],
                    rec["status"],
                    rec["items_json"],
                    rec["files_json"],
                    rec["comment"],
                    rec["created_by_uid"],
                    rec["created_by_name"],
                    rec["created_by_avatar"],
                    rec["created_at"],
                    rec["updated_by_name"],
                    rec["updated_at"],
                    rec["updated_ts"],
                    rec["history_json"],
                    rec["deleted"],
                    rec["deadline_requested"],
                    rec["deadline_agreed"],
                    rec["deadline_status"],
                    rec["deadline_by"],
                ),
            )
            if rec["client"] and not is_individual_client(rec["client"]):
                conn.execute(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, 1)",
                    (rec["client"], rec["client"].lower()),
                )
        return rec

    def set_typo_file_local_path(self, order_uid: str, file_uid: str, local_path: str) -> Optional[Dict[str, Any]]:
        from app.typo_data import parse_json_list

        with self._connect() as conn:
            row = conn.execute("SELECT * FROM typo_orders WHERE order_uid = ?", (order_uid,)).fetchone()
            if row is None:
                return None
            rec = dict(row)
            files = parse_json_list(rec.get("files_json"))
            changed = False
            for f in files:
                if str(f.get("file_uid") or "") == str(file_uid or ""):
                    f["local_path"] = str(local_path or "")
                    changed = True
            if changed:
                new_json = json.dumps(files, ensure_ascii=False)
                conn.execute(
                    "UPDATE typo_orders SET files_json = ? WHERE order_uid = ?",
                    (new_json, order_uid),
                )
                rec["files_json"] = new_json
            return rec

    def get_typo_order(self, order_uid: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM typo_orders WHERE order_uid = ?", (order_uid,)).fetchone()
            return dict(row) if row else None

    def get_typo_orders(
        self,
        status: str = "",
        query: str = "",
        include_deleted: bool = False,
        limit: int = 300,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if not include_deleted:
            clauses.append("deleted = 0")
        if status == "active":
            clauses.append("status IN ('new', 'in_progress')")
        elif status and status in ("new", "in_progress", "done"):
            clauses.append("status = ?")
            params.append(status)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        # Order: active/urgent orders first, newest order_num first
        if int(limit or 0) > 0:
            sql = (
                f"SELECT * FROM typo_orders {where_sql} "
                "ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END ASC, "
                "urgent DESC, order_num DESC, id DESC LIMIT ?"
            )
            params.append(int(limit))
        else:
            sql = (
                f"SELECT * FROM typo_orders {where_sql} "
                "ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END ASC, "
                "urgent DESC, order_num DESC, id DESC"
            )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        q = (query or "").strip().lower()
        out = []
        for r in rows:
            d = dict(r)
            if q:
                hay = " ".join(
                    [
                        str(d.get("order_num") or ""),
                        str(d.get("client") or ""),
                        str(d.get("phone") or ""),
                        str(d.get("comment") or ""),
                        str(d.get("items_json") or ""),
                        str(d.get("files_json") or ""),
                        str(d.get("created_by_name") or ""),
                    ]
                ).lower()
                if q not in hay:
                    continue
            out.append(d)
        return out

    def get_typo_status_counts(self) -> Dict[str, int]:
        counts = {"all": 0, "new": 0, "in_progress": 0, "done": 0}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM typo_orders WHERE deleted = 0 GROUP BY status"
            ).fetchall()
        for r in rows:
            st = str(r["status"] or "new")
            c = int(r["cnt"] or 0)
            counts["all"] += c
            if st in counts:
                counts[st] = c
        return counts

    def merge_remote_typo_orders(self, orders: List[Dict[str, Any]]) -> int:
        merged = 0
        for o in orders or []:
            if not str(o.get("order_uid") or "").strip():
                continue
            self.upsert_typo_order(o, from_remote=True)
            merged += 1
        return merged

    def replace_pending_typo_orders_sync(self, main_file_id: str, main_file_name: str) -> None:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_typo_orders'")
            conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES ('sync_typo_orders', ?, ?, 'Типография', 0, '{}', ?)
                """,
                (main_file_id, main_file_name, now_str),
            )

    def has_pending_typo_orders_sync(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_typo_orders'").fetchone()[0]
            return int(cnt) > 0


    # ==================== REPORTS DATA QUERY (CARTRIDGES) ====================
    def get_records_for_reports(self, file_id: str = "") -> List[Dict[str, Any]]:
        fid = (file_id or "").strip()
        with self._connect() as conn:
            if fid:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           org, cartridge, number, work, master, date_str, billed, details_json, pending
                    FROM records
                    WHERE file_id = ?
                    """,
                    (fid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           org, cartridge, number, work, master, date_str, billed, details_json, pending
                    FROM records
                    """
                ).fetchall()
        return [dict(r) for r in rows]


    # ==================== PRINTERS / EQUIPMENT RECORDS ====================
    def _recalculate_device_counts(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            UPDATE catalog_devices
            SET usage_count = MAX(1,
                COALESCE((SELECT COUNT(*) FROM printer_records WHERE printer_records.device_lower = catalog_devices.device_lower), 0)
                + COALESCE((SELECT COUNT(*) FROM computer_records WHERE computer_records.device_lower = catalog_devices.device_lower), 0)
            )
            """
        )

    def replace_printer_sheet_records(
        self,
        file_id: str,
        file_name: str,
        sheet_name: str,
        is_archive: bool,
        records: List[Dict[str, Any]],
    ) -> int:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        rules = self.get_catalog_rules()
        org_ren = dict(rules.get("org_renames") or {})
        del_orgs = {str(x).strip().lower() for x in (rules.get("deleted_orgs") or []) if str(x).strip()}
        rows_to_insert = []
        org_counts: Counter = Counter()
        dev_counts: Counter = Counter()

        for r in records:
            client_raw = str(r.get("client") or "").strip()
            client = client_raw if is_individual_client(client_raw) else _resolve_canonical_name(client_raw, org_ren)
            receipt = str(r.get("receipt") or "").strip()
            device = str(r.get("device") or "").strip()
            serial = str(r.get("serial") or "").strip()
            counter = str(r.get("counter") or "").strip()
            work = str(r.get("work") or "").strip()
            date_str = normalize_date_str(str(r.get("date_str") or ""))
            master = str(r.get("master") or "").strip()
            work_time = str(r.get("work_time") or "").strip()
            cost = str(r.get("cost") or "").strip()
            comment = str(r.get("comment") or "").strip()
            row_num = int(r.get("row_num") or 0)
            billed = 1 if r.get("billed") else 0

            rows_to_insert.append(
                (
                    file_id,
                    file_name,
                    sheet_name,
                    row_num,
                    1 if is_archive else 0,
                    client,
                    client.lower(),
                    receipt,
                    receipt.lower(),
                    device,
                    device.lower(),
                    serial,
                    serial.lower(),
                    counter,
                    work,
                    work.lower(),
                    date_str,
                    master,
                    master.lower(),
                    work_time,
                    cost,
                    comment,
                    billed,
                    0,
                )
            )
            if client and not is_individual_client(client) and not client.lower().startswith(("а0", "a0", "фл")):
                org_counts[client] += 1
            if device:
                dev_counts[device] += 1

        with self._connect() as conn:
            protected_rows = {
                int(row["row_num"])
                for row in conn.execute(
                    "SELECT row_num FROM printer_records WHERE file_id = ? AND sheet_name = ? AND pending = 1 AND row_num >= 2 AND row_num < ?",
                    (file_id, sheet_name, OFFLINE_ROW_BASE),
                ).fetchall()
            }
            for op_row in conn.execute(
                "SELECT op_type, payload_json FROM pending_ops WHERE file_id = ? AND sheet_name = ? AND op_type IN ('edit_printer_record', 'delete_printer_record')",
                (file_id, sheet_name),
            ).fetchall():
                try:
                    pl = json.loads(op_row["payload_json"] or "{}")
                    rn = int(pl.get("row_num") or 0)
                    if 2 <= rn < OFFLINE_ROW_BASE:
                        protected_rows.add(rn)
                except Exception:
                    pass

            billed_ov = self._pending_billed_overrides_locked(conn, "set_printer_billed", "printer_records", file_id, sheet_name)
            filtered_rows = []
            for row_t in rows_to_insert:
                rn_t = int(row_t[3])
                if rn_t in protected_rows:
                    continue
                if rn_t in billed_ov and int(row_t[22]) != billed_ov[rn_t]:
                    row_l = list(row_t)
                    row_l[22] = billed_ov[rn_t]
                    row_t = tuple(row_l)
                filtered_rows.append(row_t)

            conn.execute(
                "DELETE FROM printer_records WHERE file_id = ? AND sheet_name = ? AND pending = 0",
                (file_id, sheet_name),
            )
            if filtered_rows:
                conn.executemany(
                    """
                    INSERT INTO printer_records (
                        file_id, file_name, sheet_name, row_num, is_archive,
                        client, client_lower, receipt, receipt_lower, device, device_lower, serial, serial_lower,
                        counter, work, work_lower, date_str, master, master_lower,
                        work_time, cost, comment, billed, pending
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    filtered_rows,
                )

            conn.execute(
                """
                INSERT INTO sync_meta (file_id, sheet_name, is_archive, row_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_id, sheet_name) DO UPDATE SET
                    is_archive = excluded.is_archive,
                    row_count = excluded.row_count,
                    updated_at = excluded.updated_at
                """,
                (file_id, sheet_name, 1 if is_archive else 0, len(rows_to_insert), now_str),
            )

            if org_counts:
                conn.executemany(
                    "INSERT OR IGNORE INTO catalog_orgs (org, org_lower, usage_count) VALUES (?, ?, ?)",
                    [(o, o.lower(), cnt) for o, cnt in org_counts.items()],
                )
            if dev_counts:
                conn.executemany(
                    "INSERT OR IGNORE INTO catalog_devices (device, device_lower, usage_count) VALUES (?, ?, ?)",
                    [(d, d.lower(), cnt) for d, cnt in dev_counts.items()],
                )
            self._recalculate_device_counts(conn)

        return len(rows_to_insert)

    def insert_local_printer_record(self, rec: Dict[str, Any], pending: bool = True) -> int:
        client = str(rec.get("client") or "").strip()
        receipt = str(rec.get("receipt") or "").strip()
        device = str(rec.get("device") or "").strip()
        serial = str(rec.get("serial") or "").strip()
        counter = str(rec.get("counter") or "").strip()
        work = str(rec.get("work") or "").strip()
        date_str = normalize_date_str(str(rec.get("date_str") or ""))
        master = str(rec.get("master") or "").strip()
        work_time = str(rec.get("work_time") or "").strip()
        cost = str(rec.get("cost") or "").strip()
        comment = str(rec.get("comment") or "").strip()

        with self._connect() as conn:
            row_num = int(rec.get("row_num") or 0)
            if row_num <= 0:
                if pending:
                    max_r = conn.execute(
                        "SELECT COALESCE(MAX(row_num), ?) FROM printer_records WHERE file_id = ? AND sheet_name = ? AND row_num >= ?",
                        (OFFLINE_ROW_BASE, rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = max(int(max_r), OFFLINE_ROW_BASE) + 1
                else:
                    max_r = conn.execute(
                        "SELECT COALESCE(MAX(row_num), 1) FROM printer_records WHERE file_id = ? AND sheet_name = ? AND row_num < ?",
                        (rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = int(max_r) + 1

            cur = conn.execute(
                """
                INSERT INTO printer_records (
                    file_id, file_name, sheet_name, row_num, is_archive,
                    client, client_lower, receipt, receipt_lower, device, device_lower, serial, serial_lower,
                    counter, work, work_lower, date_str, master, master_lower,
                    work_time, cost, comment, billed, pending
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["file_id"],
                    rec["file_name"],
                    rec["sheet_name"],
                    row_num,
                    client,
                    client.lower(),
                    receipt,
                    receipt.lower(),
                    device,
                    device.lower(),
                    serial,
                    serial.lower(),
                    counter,
                    work,
                    work.lower(),
                    date_str,
                    master,
                    master.lower(),
                    work_time,
                    cost,
                    comment,
                    1 if rec.get("billed") else 0,
                    1 if pending else 0,
                ),
            )
            local_id = int(cur.lastrowid)

            if client and not is_individual_client(client) and not client.lower().startswith(("а0", "a0", "фл")):
                self._upsert_catalog_org_locked(conn, client, add_count=1, overwrite_case=False)
            if device:
                self._upsert_catalog_device_locked(conn, device, add_count=1, overwrite_case=False)
            return local_id

    def mark_printer_record_synced(
        self,
        local_id: int,
        actual_row_num: int,
        file_id: str = "",
        sheet_name: str = "",
    ) -> None:
        with self._connect() as conn:
            updated = 0
            if local_id > 0:
                if actual_row_num > 0:
                    cur = conn.execute(
                        "UPDATE printer_records SET row_num = ?, pending = 0 WHERE id = ?",
                        (actual_row_num, local_id),
                    )
                else:
                    cur = conn.execute("UPDATE printer_records SET pending = 0 WHERE id = ?", (local_id,))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and actual_row_num >= 2:
                conn.execute(
                    "UPDATE printer_records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(actual_row_num)),
                )

    def resolve_printer_record(
        self,
        record_id: int = 0,
        file_id: str = "",
        sheet_name: str = "",
        row_num: int = 0,
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            if record_id and int(record_id) > 0:
                row = conn.execute("SELECT * FROM printer_records WHERE id = ?", (int(record_id),)).fetchone()
                if row is not None:
                    return dict(row)
            if file_id and sheet_name and int(row_num or 0) >= 2:
                row = conn.execute(
                    """
                    SELECT * FROM printer_records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC
                    LIMIT 1
                    """,
                    (file_id, sheet_name, int(row_num)),
                ).fetchone()
                if row is not None:
                    return dict(row)
        return None

    def update_printer_record_local(self, record_id: int, updates: Dict[str, Any]) -> int:
        client = str(updates.get("client") or "").strip()
        receipt = str(updates.get("receipt") or "").strip()
        device = str(updates.get("device") or "").strip()
        serial = str(updates.get("serial") or "").strip()
        counter = str(updates.get("counter") or "").strip()
        work = str(updates.get("work") or "").strip()
        date_str = normalize_date_str(str(updates.get("date_str") or ""))
        master = str(updates.get("master") or "").strip()
        work_time = str(updates.get("work_time") or "").strip()
        cost = str(updates.get("cost") or "").strip()
        comment = str(updates.get("comment") or "").strip()
        pending = 1 if updates.get("pending") else 0
        file_id = str(updates.get("file_id") or "").strip()
        sheet_name = str(updates.get("sheet_name") or "").strip()
        row_num = int(updates.get("row_num") or 0)

        vals = (
            client,
            client.lower(),
            receipt,
            receipt.lower(),
            device,
            device.lower(),
            serial,
            serial.lower(),
            counter,
            work,
            work.lower(),
            date_str,
            master,
            master.lower(),
            work_time,
            cost,
            comment,
            pending,
        )
        upd_sql = """
            UPDATE printer_records SET
                client = ?, client_lower = ?, receipt = ?, receipt_lower = ?, device = ?, device_lower = ?,
                serial = ?, serial_lower = ?, counter = ?, work = ?, work_lower = ?,
                date_str = ?, master = ?, master_lower = ?, work_time = ?,
                cost = ?, comment = ?,
                pending = CASE WHEN pending = 1 THEN 1 ELSE ? END
            WHERE id = ?
        """
        matched_id = int(record_id or 0)
        with self._connect() as conn:
            updated = 0
            if matched_id > 0:
                cur = conn.execute(upd_sql, vals + (matched_id,))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and row_num >= 2:
                row = conn.execute(
                    """
                    SELECT id FROM printer_records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC
                    LIMIT 1
                    """,
                    (file_id, sheet_name, row_num),
                ).fetchone()
                if row is not None:
                    matched_id = int(row["id"])
                    conn.execute(upd_sql, vals + (matched_id,))

            if device:
                conn.execute(
                    "INSERT OR IGNORE INTO catalog_devices (device, device_lower, usage_count) VALUES (?, ?, 1)",
                    (device, device.lower()),
                )
        return matched_id

    def get_printer_record_by_id(self, record_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM printer_records WHERE id = ?", (int(record_id),)).fetchone()
            return dict(row) if row else None

    def set_printer_records_billed_local(self, record_ids: List[int], billed: bool) -> None:
        if not record_ids:
            return
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in record_ids)
            conn.execute(
                f"UPDATE printer_records SET billed = ? WHERE id IN ({placeholders})",
                [1 if billed else 0] + [int(x) for x in record_ids],
            )

    def clear_printer_record_pending(
        self,
        local_id: int = 0,
        file_id: str = "",
        sheet_name: str = "",
        row_num: int = 0,
    ) -> None:
        with self._connect() as conn:
            updated = 0
            if int(local_id or 0) > 0:
                cur = conn.execute("UPDATE printer_records SET pending = 0 WHERE id = ?", (int(local_id),))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and 2 <= int(row_num or 0) < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE printer_records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(row_num)),
                )

    def delete_local_printer_record(self, record_id: int, skip_trash: bool = False) -> Optional[Dict[str, Any]]:
        rec = self.resolve_printer_record(record_id=record_id)
        if not rec:
            return None
        rid = int(rec["id"])
        rn = int(rec.get("row_num") or 0)
        with self._connect() as conn:
            had_pending_create = conn.execute(
                "SELECT 1 FROM pending_ops WHERE local_record_id = ? AND op_type = 'add_printer_record' LIMIT 1",
                (rid,),
            ).fetchone()
            was_offline_only = bool(had_pending_create) or (rn >= OFFLINE_ROW_BASE) or (rn < 2)
            rec["_had_pending_create"] = bool(had_pending_create)
            rec["_was_offline_only"] = was_offline_only
            if not was_offline_only:
                first_edit = conn.execute(
                    """
                    SELECT payload_json FROM pending_ops
                    WHERE local_record_id = ? AND op_type = 'edit_printer_record'
                    ORDER BY id ASC LIMIT 1
                    """,
                    (rid,),
                ).fetchone()
                if first_edit is not None and first_edit["payload_json"]:
                    try:
                        pl_ed = json.loads(first_edit["payload_json"])
                        if isinstance(pl_ed, dict) and isinstance(pl_ed.get("expected"), dict) and pl_ed["expected"]:
                            rec["_cloud_expected"] = dict(pl_ed["expected"])
                    except Exception:
                        pass
            if not skip_trash:
                self._save_to_deleted_trash_locked(conn, "printer", rec)
            conn.execute("DELETE FROM printer_records WHERE id = ?", (rid,))
            if 2 <= rn < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE printer_records SET row_num = row_num - 1 WHERE file_id = ? AND sheet_name = ? AND row_num > ? AND row_num < ?",
                    (rec["file_id"], rec["sheet_name"], rn, OFFLINE_ROW_BASE),
                )
        return rec

    def update_pending_add_printer_payload(self, local_record_id: int, new_payload: Dict[str, Any]) -> bool:
        if local_record_id <= 0:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM pending_ops WHERE local_record_id = ? AND op_type = 'add_printer_record' ORDER BY id DESC LIMIT 1",
                (local_record_id,),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE pending_ops SET payload_json = ? WHERE id = ?",
                (json.dumps(new_payload, ensure_ascii=False), row["id"]),
            )
            return True

    def get_printer_distinct_sheets(self, file_id: str = "") -> List[str]:
        with self._connect() as conn:
            if file_id:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM printer_records WHERE file_id = ? ORDER BY is_archive ASC, sheet_name DESC",
                    (file_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM printer_records ORDER BY is_archive ASC, sheet_name DESC"
                ).fetchall()
            return [r["sheet_name"] for r in rows]

    def get_printer_sheet_records(
        self,
        file_id: str,
        sheet_name: str,
        query: str = "",
        master_filter: str = "",
        chronological: bool = True,
        limit: int = 0,
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        mf = (master_filter or "").strip().lower()
        params: List[Any] = [file_id, sheet_name]
        where = "file_id = ? AND sheet_name = ?"
        if mf:
            where += " AND master_lower LIKE ?"
            params.append(f"%{mf}%")
        if q:
            like = f"%{q}%"
            where += (
                " AND (serial_lower LIKE ? OR client_lower LIKE ? OR receipt_lower LIKE ? OR device_lower LIKE ?"
                " OR work_lower LIKE ? OR master_lower LIKE ? OR date_str LIKE ? OR cost LIKE ? OR LOWER(comment) LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like, like, like])

        with self._connect() as conn:
            if limit and limit > 0:
                sql = f"SELECT * FROM printer_records WHERE {where} ORDER BY row_num DESC, id DESC LIMIT ?"
                rows = [dict(r) for r in conn.execute(sql, params + [int(limit)]).fetchall()]
                if chronological:
                    rows.reverse()
                return rows
            order_sql = "ORDER BY row_num ASC, id ASC" if chronological else "ORDER BY row_num DESC, id DESC"
            sql = f"SELECT * FROM printer_records WHERE {where} {order_sql}"
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def count_printer_sheet_records(self, file_id: str, sheet_name: str) -> int:
        with self._connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM printer_records WHERE file_id = ? AND sheet_name = ?",
                    (file_id, sheet_name),
                ).fetchone()[0]
            )

    def search_printer_records(
        self,
        query: str = "",
        sheet_name: str = "",
        master_filter: str = "",
        only_comments: bool = False,
        limit: int = 1500,
    ) -> Tuple[List[Dict[str, Any]], int]:
        q = (query or "").strip().lower()
        mf = (master_filter or "").strip().lower()
        clauses = []
        params: List[Any] = []

        if sheet_name:
            clauses.append("sheet_name = ?")
            params.append(sheet_name)
        if mf:
            clauses.append("master_lower LIKE ?")
            params.append(f"%{mf}%")
        if only_comments:
            clauses.append("TRIM(COALESCE(comment, '')) != ''")

        order_prefix = ""
        order_params: List[Any] = []
        with self._connect() as conn:
            if q:
                q_terms = self._expand_query_aliases_locked(conn, q, include_models=False)
                like = f"%{q}%"
                or_parts = [
                    "serial_lower = ?",
                    "serial_lower LIKE ?",
                    "receipt_lower LIKE ?",
                    "device_lower LIKE ?",
                    "work_lower LIKE ?",
                    "master_lower LIKE ?",
                    "date_str LIKE ?",
                    "cost LIKE ?",
                    "LOWER(comment) LIKE ?",
                ]
                q_params: List[Any] = [q, like, like, like, like, like, like, like, like]
                for qt in q_terms:
                    or_parts.append("client_lower LIKE ?")
                    q_params.append(f"%{qt}%")
                clauses.append("(" + " OR ".join(or_parts) + ")")
                params.extend(q_params)
                order_prefix = "CASE WHEN serial_lower = ? THEN 0 WHEN serial_lower LIKE ? THEN 1 ELSE 2 END, "
                order_params = [q, f"{q}%"]

            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM printer_records {where_sql}", params
            ).fetchone()["cnt"]
            date_sort_sql, date_cutoff = self._date_sort_sql_and_cutoff()
            sql = (
                f"SELECT * FROM printer_records {where_sql} "
                f"ORDER BY {order_prefix}{date_sort_sql} DESC, is_archive ASC, row_num DESC, id DESC "
                f"LIMIT ?"
            )
            rows = [dict(r) for r in conn.execute(sql, params + order_params + [date_cutoff, int(limit)]).fetchall()]
            rows.reverse()
            return rows, int(total)

    def find_printer_history_by_serial(self, serial: str, limit: int = 25) -> List[Dict[str, Any]]:
        s = (serial or "").strip().lower()
        if not s:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM printer_records
                WHERE serial_lower = ?
                ORDER BY is_archive ASC, sheet_name DESC, row_num DESC, id DESC
                LIMIT ?
                """,
                (s, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_all_devices(self, by_frequency: bool = True) -> List[str]:
        order = "ORDER BY usage_count DESC, device_lower ASC" if by_frequency else "ORDER BY device_lower ASC"
        with self._connect() as conn:
            rows = conn.execute(f"SELECT device FROM catalog_devices {order}").fetchall()
            return [r["device"] for r in rows if r["device"]]

    def get_printer_stats(self) -> Dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM printer_records").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM printer_records WHERE is_archive = 0").fetchone()[0]
            archive = conn.execute("SELECT COUNT(*) FROM printer_records WHERE is_archive = 1").fetchone()[0]
            devices = conn.execute("SELECT COUNT(*) FROM catalog_devices").fetchone()[0]
            return {
                "total": int(total),
                "active": int(active),
                "archive": int(archive),
                "devices": int(devices),
            }

    def get_printer_records_for_reports(self, file_id: str = "") -> List[Dict[str, Any]]:
        fid = (file_id or "").strip()
        with self._connect() as conn:
            if fid:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           client, receipt, device, serial, counter, work, date_str, master, work_time, cost, billed, pending
                    FROM printer_records
                    WHERE file_id = ?
                    """,
                    (fid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           client, receipt, device, serial, counter, work, date_str, master, work_time, cost, billed, pending
                    FROM printer_records
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    # ==================== Deferred "В работе" Cartridge Buffer ====================
    def add_buffer_item(self, item: Dict[str, Any]) -> int:
        org = str(item.get("org") or "").strip()
        cart = str(item.get("cartridge") or "").strip()
        is_ink = 1 if item.get("is_inkjet") else 0
        now_s = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO work_buffer_items (
                    file_id, file_name, sheet_name, batch_key, org,
                    cartridge, number, work, master, date_str,
                    wear, comment, details_json, is_inkjet, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(item.get("file_id") or ""),
                    str(item.get("file_name") or ""),
                    str(item.get("sheet_name") or ""),
                    str(item.get("batch_key") or org.lower()),
                    org,
                    cart,
                    str(item.get("number") or "").strip(),
                    str(item.get("work") or "").strip(),
                    str(item.get("master") or "").strip(),
                    str(item.get("date_str") or "").strip(),
                    int(item.get("wear") or 0),
                    str(item.get("comment") or "").strip(),
                    str(item.get("details_json") or ""),
                    is_ink,
                    now_s,
                ),
            )
            new_id = int(cur.lastrowid)
            if org and not is_individual_client(org):
                self._upsert_catalog_org_locked(conn, org, add_count=1, overwrite_case=False)
            if cart:
                self._upsert_catalog_model_locked(conn, cart, is_inkjet=is_ink, add_count=1, overwrite_case=False, update_inkjet=False)
            return new_id

    def allocate_new_buffer_batch_key(self, file_id: str, org: str) -> str:
        """
        Allocates a unique batch_key for a new independent deferred party of `org` in `file_id`:
        - First active party -> base_key (e.g. 'агроинформ' or '__fl__')
        - Subsequent parallel parties -> 'base_key::2', 'base_key::3', ...
        """
        o_clean = str(org or "").strip()
        base = "__fl__" if is_individual_client(o_clean) else o_clean.lower()
        if not base:
            base = "client"
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT batch_key FROM work_buffer_items WHERE file_id = ?",
                (str(file_id or ""),),
            ).fetchall()
        existing = [str(r["batch_key"] or "") for r in rows]
        same_family = [k for k in existing if k == base or k.startswith(base + "::")]
        if not same_family:
            return base
        max_n = 1
        for k in same_family:
            if k == base:
                max_n = max(max_n, 1)
            else:
                tail = k.split("::", 1)[1]
                try:
                    max_n = max(max_n, int(tail))
                except ValueError:
                    max_n = max(max_n, 1)
        return f"{base}::{max_n + 1}"

    def get_buffer_batches(self, file_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    batch_key,
                    MIN(org) AS org,
                    COUNT(*) AS item_count,
                    MIN(created_at) AS first_created,
                    MAX(date_str) AS last_date
                FROM work_buffer_items
                WHERE file_id = ?
                GROUP BY batch_key
                ORDER BY MIN(id) ASC
                """,
                (str(file_id or ""),),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_buffer_items(self, file_id: str, batch_key: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM work_buffer_items
                WHERE file_id = ? AND batch_key = ?
                ORDER BY id ASC
                """,
                (str(file_id or ""), str(batch_key or "")),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_buffer_item_by_id(self, item_id: int) -> Optional[Dict[str, Any]]:
        if int(item_id or 0) <= 0:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM work_buffer_items WHERE id = ?", (int(item_id),)).fetchone()
            return dict(row) if row else None

    def update_buffer_item(self, item_id: int, updates: Dict[str, Any]) -> bool:
        iid = int(item_id or 0)
        if iid <= 0:
            return False
        org = str(updates.get("org") or "").strip()
        batch_key = str(updates.get("batch_key") or ("__fl__" if is_individual_client(org) else org.lower())).strip()
        cart = str(updates.get("cartridge") or "").strip()
        num = str(updates.get("number") or "").strip()
        work = str(updates.get("work") or "").strip()
        master = str(updates.get("master") or "").strip()
        date_str = normalize_date_str(str(updates.get("date_str") or ""))
        wear = int(updates.get("wear") or 0)
        comment = str(updates.get("comment") or "").strip()
        details_json = str(updates.get("details_json") or "").strip()
        is_ink = 1 if updates.get("is_inkjet") else 0
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE work_buffer_items SET
                    batch_key = ?, org = ?, cartridge = ?, number = ?, work = ?,
                    master = ?, date_str = ?, wear = ?, comment = ?, details_json = ?, is_inkjet = ?
                WHERE id = ?
                """,
                (batch_key, org, cart, num, work, master, date_str, wear, comment, details_json, is_ink, iid),
            )
            if org and not is_individual_client(org):
                self._upsert_catalog_org_locked(conn, org, add_count=0, overwrite_case=False)
            if cart and cart != "…":
                self._upsert_catalog_model_locked(conn, cart, is_inkjet=is_ink, add_count=0, overwrite_case=False, update_inkjet=True)
            return int(cur.rowcount or 0) > 0

    def delete_buffer_items_batch(self, item_ids: List[int]) -> int:
        clean_ids = [int(i) for i in (item_ids or []) if int(i) > 0]
        if not clean_ids:
            return 0
        with self._connect() as conn:
            for iid in clean_ids:
                conn.execute("DELETE FROM work_buffer_items WHERE id = ?", (iid,))
        return len(clean_ids)

    def delete_buffer_batch(self, file_id: str, batch_key: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM work_buffer_items WHERE file_id = ? AND batch_key = ?",
                (str(file_id or ""), str(batch_key or "")),
            )
            return int(cur.rowcount or 0)

    def find_buffer_by_number(self, number: str) -> List[Dict[str, Any]]:
        num = str(number or "").strip()
        if not num:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_buffer_items WHERE number = ? ORDER BY id DESC LIMIT 10",
                (num,),
            ).fetchall()
            return [dict(r) for r in rows]

    def count_buffer_matches(self, query: str) -> int:
        q = str(query or "").strip().lower()
        if not q:
            return 0
        like = f"%{q}%"
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM work_buffer_items
                WHERE LOWER(org) LIKE ? OR LOWER(cartridge) LIKE ? OR LOWER(number) LIKE ?
                   OR LOWER(work) LIKE ? OR LOWER(comment) LIKE ?
                """,
                (like, like, like, like, like),
            ).fetchone()
            return int(row[0] or 0)

    def get_active_typo_order_uids(self) -> Set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT order_uid FROM typo_orders WHERE deleted = 0").fetchall()
            return {str(r["order_uid"]) for r in rows if str(r["order_uid"] or "").strip()}

    def get_unconfirmed_typo_orders(self, exclude_creator_uid: str = "") -> List[Dict[str, Any]]:
        ex = str(exclude_creator_uid or "").strip()
        with self._connect() as conn:
            if ex:
                rows = conn.execute(
                    """
                    SELECT * FROM typo_orders
                    WHERE deleted = 0 AND status != 'done'
                      AND LOWER(deadline_status) = 'pending'
                      AND created_by_uid != ?
                    ORDER BY urgent DESC, order_num DESC
                    """,
                    (ex,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM typo_orders
                    WHERE deleted = 0 AND status != 'done'
                      AND LOWER(deadline_status) = 'pending'
                    ORDER BY urgent DESC, order_num DESC
                    """
                ).fetchall()
            return [dict(r) for r in rows]

    def purge_workstation_private_data(self, app_dir: Optional[Path] = None) -> Dict[str, int]:
        """
        Clears workstation-private data when the app folder is cloned to another PC or when
        the user clicks 'Новый профиль для этого ПК':
          - Removes received chat files inside app_dir (NEVER touches files outside app_dir!)
          - Clears chat_messages, work_buffer_items, pending_ops
          - Removes un-synced local-only rows (pending=1, row_num<=0) and resets pending flag
        Preserves shared journals, archives, catalogs, price list, typography orders & settings.
        """
        deleted_files = 0
        app_root = ""
        if app_dir is not None:
            try:
                app_root = os.path.normcase(str(Path(app_dir).resolve()))
            except Exception:
                app_root = ""

        with self._connect() as conn:
            if app_root:
                file_rows = conn.execute(
                    "SELECT DISTINCT file_path FROM chat_messages WHERE direction = 'in' AND file_path != ''"
                ).fetchall()
                for fr in file_rows:
                    fp = str(fr["file_path"] or "").strip()
                    if not fp or not os.path.isfile(fp):
                        continue
                    try:
                        target_norm = os.path.normcase(str(Path(fp).resolve()))
                        if os.path.commonpath([app_root, target_norm]) == app_root:
                            os.remove(fp)
                            deleted_files += 1
                    except Exception:
                        pass

            chat_cnt = int(conn.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0] or 0)
            buf_cnt = int(conn.execute("SELECT COUNT(*) FROM work_buffer_items").fetchone()[0] or 0)
            ops_cnt = int(conn.execute("SELECT COUNT(*) FROM pending_ops").fetchone()[0] or 0)

            conn.execute("DELETE FROM chat_messages")
            conn.execute("DELETE FROM work_buffer_items")
            conn.execute("DELETE FROM pending_ops")
            conn.execute("DELETE FROM records WHERE pending = 1 AND row_num <= 0")
            conn.execute("UPDATE records SET pending = 0 WHERE pending != 0")
            conn.execute("DELETE FROM printer_records WHERE pending = 1 AND row_num <= 0")
            conn.execute("UPDATE printer_records SET pending = 0 WHERE pending != 0")
            conn.execute("DELETE FROM computer_records WHERE pending = 1 AND row_num <= 0")
            conn.execute("UPDATE computer_records SET pending = 0 WHERE pending != 0")

        return {
            "chat_messages": chat_cnt,
            "chat_files": deleted_files,
            "work_buffer": buf_cnt,
            "pending_ops": ops_cnt,
        }

    # ==================== UNIFIED CLOUD CATALOGS & DISCONNECTED TABLE CLEANUP ====================
    def _load_catalog_rules_locked(self, conn: sqlite3.Connection) -> Dict[str, Any]:
        row = conn.execute("SELECT meta_value FROM app_meta WHERE meta_key = 'catalog_rules_json'").fetchone()
        base: Dict[str, Any] = {
            "deleted_orgs": [],
            "org_renames": {},
            "deleted_models": [],
            "model_renames": {},
            "deleted_devices": [],
            "updated_ts": 0.0,
        }
        if row is not None and row["meta_value"]:
            try:
                parsed = json.loads(row["meta_value"])
                if isinstance(parsed, dict):
                    base.update(parsed)
            except Exception:
                pass
        return base

    def _save_catalog_rules_locked(self, conn: sqlite3.Connection, rules: Dict[str, Any]) -> None:
        rules["updated_ts"] = datetime.now().timestamp()
        conn.execute(
            "INSERT INTO app_meta (meta_key, meta_value) VALUES ('catalog_rules_json', ?) "
            "ON CONFLICT(meta_key) DO UPDATE SET meta_value = excluded.meta_value",
            (json.dumps(rules, ensure_ascii=False),),
        )

    def get_catalog_rules(self) -> Dict[str, Any]:
        with self._connect() as conn:
            return self._load_catalog_rules_locked(conn)

    def record_org_rule(self, deleted: Optional[List[str]] = None, rename_map: Optional[Dict[str, str]] = None) -> None:
        with self._connect() as conn:
            rules = self._load_catalog_rules_locked(conn)
            del_set = {str(x).strip().lower() for x in (rules.get("deleted_orgs") or []) if str(x).strip()}
            ren = dict(rules.get("org_renames") or {})
            for d in deleted or []:
                dl = str(d or "").strip().lower()
                if dl:
                    del_set.add(dl)
            for old_o, new_o in (rename_map or {}).items():
                old_clean = str(old_o or "").strip()
                ol = old_clean.lower()
                nc = str(new_o or "").strip()
                if ol and nc and (ol != nc.lower() or old_clean != nc):
                    ren[ol] = nc
                    for k_ex, v_ex in list(ren.items()):
                        if str(v_ex or "").strip().lower() in (ol, nc.lower()):
                            ren[k_ex] = nc
                    del_set.discard(nc.lower())
            rules["deleted_orgs"] = sorted(del_set)[-2000:]
            rules["org_renames"] = ren
            self._save_catalog_rules_locked(conn, rules)

    def record_model_rule(self, deleted: Optional[List[str]] = None, rename_map: Optional[Dict[str, str]] = None) -> None:
        with self._connect() as conn:
            rules = self._load_catalog_rules_locked(conn)
            del_set = {str(x).strip().lower() for x in (rules.get("deleted_models") or []) if str(x).strip()}
            ren = dict(rules.get("model_renames") or {})
            for d in deleted or []:
                dl = str(d or "").strip().lower()
                if dl:
                    del_set.add(dl)
            for old_m, new_m in (rename_map or {}).items():
                old_clean = str(old_m or "").strip()
                ol = old_clean.lower()
                nc = str(new_m or "").strip()
                if ol and nc and (ol != nc.lower() or old_clean != nc):
                    ren[ol] = nc
                    for k_ex, v_ex in list(ren.items()):
                        if str(v_ex or "").strip().lower() in (ol, nc.lower()):
                            ren[k_ex] = nc
                    del_set.discard(nc.lower())
            rules["deleted_models"] = sorted(del_set)[-2000:]
            rules["model_renames"] = ren
            self._save_catalog_rules_locked(conn, rules)

    def get_catalog_snapshot(self) -> Dict[str, Any]:
        with self._connect() as conn:
            orgs = [
                r["org"]
                for r in conn.execute("SELECT org FROM catalog_orgs ORDER BY usage_count DESC, org_lower ASC").fetchall()
                if not is_individual_client(r["org"])
            ]
            models = [
                [r["model"], int(r["is_inkjet"] or 0)]
                for r in conn.execute("SELECT model, is_inkjet FROM catalog_models ORDER BY usage_count DESC, model_lower ASC").fetchall()
            ]
            devices = [
                r["device"]
                for r in conn.execute("SELECT device FROM catalog_devices ORDER BY usage_count DESC, device_lower ASC").fetchall()
            ]
            rules = self._load_catalog_rules_locked(conn)
        return {
            "orgs": orgs,
            "models": models,
            "devices": devices,
            "rules": rules,
        }

    def apply_remote_catalog_snapshot(self, snap: Dict[str, Any], prefer_local: bool = False) -> None:
        if not isinstance(snap, dict):
            return
        with self._connect() as conn:
            local_rules = self._load_catalog_rules_locked(conn)
            rem_rules = snap.get("rules") if isinstance(snap.get("rules"), dict) else {}

            local_ts = float(local_rules.get("updated_ts") or 0.0)
            rem_ts = float(rem_rules.get("updated_ts") or 0.0)
            local_newer = bool(prefer_local) or (local_ts > rem_ts)

            del_orgs = {str(x).strip().lower() for x in (local_rules.get("deleted_orgs") or []) if str(x).strip()}
            del_orgs |= {str(x).strip().lower() for x in (rem_rules.get("deleted_orgs") or []) if str(x).strip()}
            org_ren: Dict[str, str] = {}
            first_o, second_o = (rem_rules.get("org_renames") or {}, local_rules.get("org_renames") or {}) if local_newer else (local_rules.get("org_renames") or {}, rem_rules.get("org_renames") or {})
            for src_map in (first_o, second_o):
                for k, v in src_map.items():
                    kl = str(k or "").strip().lower()
                    vc = str(v or "").strip()
                    if kl and vc:
                        org_ren[kl] = vc

            del_models = {str(x).strip().lower() for x in (local_rules.get("deleted_models") or []) if str(x).strip()}
            del_models |= {str(x).strip().lower() for x in (rem_rules.get("deleted_models") or []) if str(x).strip()}
            mod_ren: Dict[str, str] = {}
            first_m, second_m = (rem_rules.get("model_renames") or {}, local_rules.get("model_renames") or {}) if local_newer else (local_rules.get("model_renames") or {}, rem_rules.get("model_renames") or {})
            for src_map in (first_m, second_m):
                for k, v in src_map.items():
                    kl = str(k or "").strip().lower()
                    vc = str(v or "").strip()
                    if kl and vc:
                        mod_ren[kl] = vc

            for raw_org in snap.get("orgs") or []:
                o = _resolve_canonical_name(str(raw_org or "").strip(), org_ren)
                if not o or is_individual_client(o):
                    continue
                ol = o.lower()
                if ol in del_orgs:
                    continue
                self._upsert_catalog_org_locked(conn, o, add_count=0, overwrite_case=(ol in org_ren))

            for old_l, target_name in org_ren.items():
                tgt_res = _resolve_canonical_name(target_name, org_ren)
                if not tgt_res:
                    continue
                if old_l != tgt_res.lower():
                    conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ?", (old_l,))
                conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ? AND org != ?", (tgt_res.lower(), tgt_res))
                if not is_individual_client(tgt_res) and tgt_res.lower() not in del_orgs:
                    self._upsert_catalog_org_locked(conn, tgt_res, add_count=0, overwrite_case=True)
            for dl in del_orgs:
                conn.execute("DELETE FROM catalog_orgs WHERE org_lower = ?", (dl,))

            for item in snap.get("models") or []:
                if isinstance(item, (list, tuple)) and len(item) >= 1:
                    m_name = _resolve_canonical_name(str(item[0] or "").strip(), mod_ren)
                    is_ink = 1 if (len(item) >= 2 and int(item[1] or 0)) else 0
                else:
                    m_name = _resolve_canonical_name(str(item or "").strip(), mod_ren)
                    is_ink = 0
                if not m_name:
                    continue
                ml = m_name.lower()
                if ml in del_models:
                    continue
                self._upsert_catalog_model_locked(
                    conn,
                    m_name,
                    is_inkjet=is_ink,
                    add_count=0,
                    overwrite_case=(ml in mod_ren),
                    update_inkjet=True,
                )

            for old_l, target_name in mod_ren.items():
                tgt_res = _resolve_canonical_name(target_name, mod_ren)
                if not tgt_res:
                    continue
                if old_l != tgt_res.lower():
                    conn.execute("DELETE FROM catalog_models WHERE model_lower = ?", (old_l,))
                conn.execute("DELETE FROM catalog_models WHERE model_lower = ? AND model != ?", (tgt_res.lower(), tgt_res))
                if tgt_res.lower() not in del_models:
                    self._upsert_catalog_model_locked(
                        conn,
                        tgt_res,
                        is_inkjet=None,
                        add_count=0,
                        overwrite_case=True,
                        update_inkjet=False,
                    )
            for dl in del_models:
                conn.execute("DELETE FROM catalog_models WHERE model_lower = ?", (dl,))

            for raw_dev in snap.get("devices") or []:
                d = str(raw_dev or "").strip()
                if d:
                    self._upsert_catalog_device_locked(conn, d, add_count=0, overwrite_case=False)

            merged_rules = {
                "deleted_orgs": sorted(del_orgs)[-2000:],
                "org_renames": org_ren,
                "deleted_models": sorted(del_models)[-2000:],
                "model_renames": mod_ren,
                "deleted_devices": list(rem_rules.get("deleted_devices") or local_rules.get("deleted_devices") or []),
                "updated_ts": max(float(local_rules.get("updated_ts") or 0.0), float(rem_rules.get("updated_ts") or 0.0)),
            }
            self._deduplicate_catalogs_case_insensitive_locked(conn, merged_rules)
            self._apply_catalog_renames_to_records_locked(conn, org_ren, mod_ren)
            self._recalculate_catalog_counts(conn)
            self._save_catalog_rules_locked(conn, merged_rules)

    def replace_pending_catalog_sync(self, main_file_id: str, main_file_name: str) -> None:
        if not main_file_id:
            return
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_catalogs'")
            conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES ('sync_catalogs', ?, ?, '_Справочники', 0, '{}', ?)
                """,
                (main_file_id, main_file_name, now_str),
            )

    def has_pending_catalog_sync(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_catalogs'").fetchone()[0]
            return int(cnt) > 0

    def purge_disconnected_tables(
        self,
        active_cartridge_ids: List[str],
        printers_file_id: str = "",
        computers_file_id: Optional[str] = None,
    ) -> Dict[str, int]:
        """Removes cached records/sync_meta/pending_ops of tables disconnected in Settings (e.g. old Test sheets)."""
        keep_cart = {str(fid or "").strip() for fid in (active_cartridge_ids or []) if str(fid or "").strip()}
        keep_prn = str(printers_file_id or "").strip()
        keep_comp = str(computers_file_id or "").strip() if computers_file_id is not None else None
        keep_all = set(keep_cart)
        if keep_prn:
            keep_all.add(keep_prn)
        if keep_comp:
            keep_all.add(keep_comp)

        removed_cart = 0
        removed_prn = 0
        removed_comp = 0
        with self._connect() as conn:
            if keep_cart:
                ph = ",".join("?" for _ in keep_cart)
                cur = conn.execute(f"DELETE FROM records WHERE file_id NOT IN ({ph})", tuple(keep_cart))
                removed_cart = int(cur.rowcount or 0)
            else:
                cur = conn.execute("DELETE FROM records")
                removed_cart = int(cur.rowcount or 0)

            if keep_prn:
                cur2 = conn.execute("DELETE FROM printer_records WHERE file_id != ?", (keep_prn,))
                removed_prn = int(cur2.rowcount or 0)
            else:
                cur2 = conn.execute("DELETE FROM printer_records")
                removed_prn = int(cur2.rowcount or 0)

            if keep_comp is not None:
                if keep_comp:
                    cur3 = conn.execute("DELETE FROM computer_records WHERE file_id != ?", (keep_comp,))
                    removed_comp = int(cur3.rowcount or 0)
                else:
                    cur3 = conn.execute("DELETE FROM computer_records")
                    removed_comp = int(cur3.rowcount or 0)

            if keep_all:
                ph_all = ",".join("?" for _ in keep_all)
                conn.execute(f"DELETE FROM sync_meta WHERE file_id NOT IN ({ph_all})", tuple(keep_all))
                conn.execute(
                    f"DELETE FROM pending_ops WHERE file_id NOT IN ({ph_all}) "
                    "AND op_type NOT IN ('sync_price', 'sync_catalogs', 'sync_typo_orders', 'sync_typo_services', 'upsert_profile', 'sync_tables_registry', 'sync_workload')",
                    tuple(keep_all),
                )
            else:
                conn.execute("DELETE FROM sync_meta")

            if removed_cart > 0:
                self._recalculate_catalog_counts(conn)
            if removed_prn > 0 or removed_comp > 0:
                self._recalculate_device_counts(conn)

        return {"cartridges": removed_cart, "printers": removed_prn, "computers": removed_comp}

    def purge_missing_sheets(self, file_id: str, existing_sheet_names: List[str]) -> int:
        """Removes cached rows of ghost/deleted sheets (e.g. old '2027' test sheet) that no longer exist in Google."""
        fid = str(file_id or "").strip()
        keep = {str(s or "").strip() for s in (existing_sheet_names or []) if str(s or "").strip()}
        if not fid or not keep:
            return 0
        ph = ",".join("?" for _ in keep)
        with self._connect() as conn:
            cur = conn.execute(
                f"DELETE FROM records WHERE file_id = ? AND pending = 0 AND sheet_name NOT IN ({ph})",
                [fid] + list(keep),
            )
            removed = int(cur.rowcount or 0)
            if removed > 0:
                conn.execute(
                    f"DELETE FROM sync_meta WHERE file_id = ? AND sheet_name NOT IN ({ph})",
                    [fid] + list(keep),
                )
                self._recalculate_catalog_counts(conn)
            return removed

    def get_active_year_printer_records(self, active_year: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM printer_records
                WHERE sheet_name = ?
                ORDER BY row_num ASC, id ASC
                """,
                (str(active_year or "2027"),),
            ).fetchall()
            return [dict(r) for r in rows]

    # ==================== COMPUTERS & ELECTRONICS RECORDS ====================
    @staticmethod
    def _parse_money_int_safe(raw: Any) -> int:
        s = str(raw or "").strip()
        if not s:
            return 0
        tot = 0
        for part in s.replace(",", ".").split("+"):
            m = re.search(r"\d+(?:\.\d+)?", part)
            if m:
                try:
                    tot += int(round(float(m.group(0))))
                except ValueError:
                    pass
        return max(0, tot)

    def replace_computer_sheet_records(
        self,
        file_id: str,
        file_name: str,
        sheet_name: str,
        is_archive: bool,
        records: List[Dict[str, Any]],
    ) -> int:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        rules = self.get_catalog_rules()
        org_ren = dict(rules.get("org_renames") or {})
        rows_to_insert = []
        org_counts: Counter = Counter()
        dev_counts: Counter = Counter()

        for r in records:
            client_raw = str(r.get("client") or "").strip()
            client = client_raw if is_individual_client(client_raw) else _resolve_canonical_name(client_raw, org_ren)
            receipt = str(r.get("receipt") or "").strip()
            dev_type = str(r.get("dev_type") or "").strip()
            device = str(r.get("device") or "").strip()
            serial = str(r.get("serial") or "").strip()
            work = str(r.get("work") or "").strip()
            date_str = normalize_date_str(str(r.get("date_str") or ""))
            master = str(r.get("master") or "").strip()
            ext_master = str(r.get("ext_master") or "").strip()
            ext_payout = max(0, int(r.get("ext_payout") or 0))
            cost = str(r.get("cost") or "").strip()
            total_rub = int(r.get("total_rub") or 0)
            if total_rub <= 0 and cost:
                total_rub = self._parse_money_int_safe(cost)
            our_rev = int(r.get("our_revenue") or 0)
            if our_rev <= 0 and total_rub > 0:
                our_rev = max(0, total_rub - ext_payout)
            comment = str(r.get("comment") or "").strip()
            row_num = int(r.get("row_num") or 0)
            billed = 1 if r.get("billed") else 0

            rows_to_insert.append(
                (
                    file_id, file_name, sheet_name, row_num, 1 if is_archive else 0,
                    client, client.lower(), receipt, receipt.lower(),
                    dev_type, dev_type.lower(), device, device.lower(),
                    serial, serial.lower(), work, work.lower(),
                    date_str, master, master.lower(),
                    ext_master, ext_master.lower(), ext_payout,
                    cost, total_rub, our_rev, comment, billed, 0,
                )
            )
            if client and not is_individual_client(client) and not client.lower().startswith("а00"):
                org_counts[client] += 1
            if device:
                dev_counts[device] += 1

        with self._connect() as conn:
            pending_rows = set()
            if not is_archive:
                p_cur = conn.execute(
                    "SELECT row_num FROM computer_records WHERE file_id = ? AND sheet_name = ? AND pending = 1 AND row_num >= 2 AND row_num < ?",
                    (file_id, sheet_name, OFFLINE_ROW_BASE),
                ).fetchall()
                pending_rows = {int(r["row_num"]) for r in p_cur}
                for op_row in conn.execute(
                    "SELECT op_type, payload_json FROM pending_ops WHERE file_id = ? AND sheet_name = ? AND op_type IN ('edit_computer_record', 'delete_computer_record')",
                    (file_id, sheet_name),
                ).fetchall():
                    try:
                        pl = json.loads(op_row["payload_json"] or "{}")
                        rn = int(pl.get("row_num") or 0)
                        if 2 <= rn < OFFLINE_ROW_BASE:
                            pending_rows.add(rn)
                    except Exception:
                        pass

            billed_ov = (
                self._pending_billed_overrides_locked(conn, "set_computer_billed", "computer_records", file_id, sheet_name)
                if not is_archive
                else {}
            )
            if pending_rows or billed_ov:
                new_rows_c = []
                for row_t in rows_to_insert:
                    rn_t = int(row_t[3])
                    if rn_t in pending_rows:
                        continue
                    if rn_t in billed_ov and int(row_t[27]) != billed_ov[rn_t]:
                        row_l = list(row_t)
                        row_l[27] = billed_ov[rn_t]
                        row_t = tuple(row_l)
                    new_rows_c.append(row_t)
                rows_to_insert = new_rows_c

            conn.execute(
                "DELETE FROM computer_records WHERE file_id = ? AND sheet_name = ? AND pending = 0",
                (file_id, sheet_name),
            )
            if rows_to_insert:
                conn.executemany(
                    """
                    INSERT INTO computer_records (
                        file_id, file_name, sheet_name, row_num, is_archive,
                        client, client_lower, receipt, receipt_lower,
                        dev_type, dev_type_lower, device, device_lower,
                        serial, serial_lower, work, work_lower,
                        date_str, master, master_lower,
                        ext_master, ext_master_lower, ext_payout,
                        cost, total_rub, our_revenue, comment, billed, pending
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )

            conn.execute(
                """
                INSERT INTO sync_meta (file_id, sheet_name, is_archive, row_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(file_id, sheet_name) DO UPDATE SET
                    is_archive = excluded.is_archive,
                    row_count = excluded.row_count,
                    updated_at = excluded.updated_at
                """,
                (file_id, sheet_name, 1 if is_archive else 0, len(rows_to_insert), now_str),
            )

            rules = self._load_catalog_rules_locked(conn)
            del_orgs = set(rules.get("deleted_orgs") or [])
            for org_nm, cnt in org_counts.items():
                if org_nm.lower() in del_orgs:
                    continue
                self._upsert_catalog_org_locked(conn, org_nm, add_count=int(cnt), overwrite_case=False)
            for dev_nm, cnt in dev_counts.items():
                self._upsert_catalog_device_locked(conn, dev_nm, add_count=int(cnt), overwrite_case=False)
            self._recalculate_device_counts(conn)
        return len(rows_to_insert)

    def insert_local_computer_record(self, rec: Dict[str, Any], pending: bool = True) -> int:
        client = str(rec.get("client") or "").strip()
        receipt = str(rec.get("receipt") or "").strip()
        dev_type = str(rec.get("dev_type") or "").strip()
        device = str(rec.get("device") or "").strip()
        serial = str(rec.get("serial") or "").strip()
        work = str(rec.get("work") or "").strip()
        date_str = normalize_date_str(str(rec.get("date_str") or ""))
        master = str(rec.get("master") or "").strip()
        ext_master = str(rec.get("ext_master") or "").strip()
        ext_payout = max(0, int(rec.get("ext_payout") or 0))
        cost = str(rec.get("cost") or "").strip()
        total_rub = int(rec.get("total_rub") or 0) or self._parse_money_int_safe(cost)
        our_rev = max(0, total_rub - ext_payout) if total_rub > 0 else 0
        comment = str(rec.get("comment") or "").strip()
        billed = 1 if rec.get("billed") else 0

        with self._connect() as conn:
            row_num = int(rec.get("row_num") or 0)
            if row_num <= 0:
                if pending:
                    mx = conn.execute(
                        "SELECT COALESCE(MAX(row_num), ?) FROM computer_records WHERE file_id = ? AND sheet_name = ? AND row_num >= ?",
                        (OFFLINE_ROW_BASE, rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = max(int(mx), OFFLINE_ROW_BASE) + 1
                else:
                    mx = conn.execute(
                        "SELECT COALESCE(MAX(row_num), 1) FROM computer_records WHERE file_id = ? AND sheet_name = ? AND row_num < ?",
                        (rec["file_id"], rec["sheet_name"], OFFLINE_ROW_BASE),
                    ).fetchone()[0]
                    row_num = int(mx) + 1
            cur = conn.execute(
                """
                INSERT INTO computer_records (
                    file_id, file_name, sheet_name, row_num, is_archive,
                    client, client_lower, receipt, receipt_lower,
                    dev_type, dev_type_lower, device, device_lower,
                    serial, serial_lower, work, work_lower,
                    date_str, master, master_lower,
                    ext_master, ext_master_lower, ext_payout,
                    cost, total_rub, our_revenue, comment, billed, pending
                ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["file_id"], rec["file_name"], rec["sheet_name"], row_num,
                    client, client.lower(), receipt, receipt.lower(),
                    dev_type, dev_type.lower(), device, device.lower(),
                    serial, serial.lower(), work, work.lower(),
                    date_str, master, master.lower(),
                    ext_master, ext_master.lower(), ext_payout,
                    cost, total_rub, our_rev, comment, billed, 1 if pending else 0,
                ),
            )
            if client and not is_individual_client(client) and not client.lower().startswith("а00"):
                self._upsert_catalog_org_locked(conn, client, add_count=1, overwrite_case=False)
            if device:
                self._upsert_catalog_device_locked(conn, device, add_count=1, overwrite_case=False)
            return int(cur.lastrowid)

    def mark_computer_record_synced(
        self, local_id: int, row_num: int, file_id: str = "", sheet_name: str = ""
    ) -> None:
        with self._connect() as conn:
            updated = 0
            if int(local_id or 0) > 0:
                if int(row_num or 0) >= 2:
                    cur = conn.execute(
                        "UPDATE computer_records SET row_num = ?, pending = 0 WHERE id = ?",
                        (int(row_num), int(local_id)),
                    )
                else:
                    cur = conn.execute("UPDATE computer_records SET pending = 0 WHERE id = ?", (int(local_id),))
                updated = int(cur.rowcount or 0)
            if updated == 0 and file_id and sheet_name and int(row_num or 0) >= 2:
                conn.execute(
                    "UPDATE computer_records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(row_num)),
                )

    def resolve_computer_record(
        self, record_id: int = 0, file_id: str = "", sheet_name: str = "", row_num: int = 0
    ) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            if int(record_id or 0) > 0:
                row = conn.execute("SELECT * FROM computer_records WHERE id = ?", (int(record_id),)).fetchone()
                if row:
                    return dict(row)
            if file_id and sheet_name and int(row_num or 0) >= 2:
                row = conn.execute(
                    """
                    SELECT * FROM computer_records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC LIMIT 1
                    """,
                    (file_id, sheet_name, int(row_num)),
                ).fetchone()
                if row:
                    return dict(row)
        return None

    def update_computer_record_local(self, record_id: int, updates: Dict[str, Any]) -> int:
        client = str(updates.get("client") or "").strip()
        receipt = str(updates.get("receipt") or "").strip()
        dev_type = str(updates.get("dev_type") or "").strip()
        device = str(updates.get("device") or "").strip()
        serial = str(updates.get("serial") or "").strip()
        work = str(updates.get("work") or "").strip()
        date_str = normalize_date_str(str(updates.get("date_str") or ""))
        master = str(updates.get("master") or "").strip()
        ext_master = str(updates.get("ext_master") or "").strip()
        ext_payout = max(0, int(updates.get("ext_payout") or 0))
        cost = str(updates.get("cost") or "").strip()
        total_rub = int(updates.get("total_rub") or 0) or self._parse_money_int_safe(cost)
        our_rev = max(0, total_rub - ext_payout) if total_rub > 0 else 0
        comment = str(updates.get("comment") or "").strip()
        pending_val = 1 if updates.get("pending", True) else 0
        file_id = str(updates.get("file_id") or "")
        sheet_name = str(updates.get("sheet_name") or "")
        row_num = int(updates.get("row_num") or 0)

        sql_set = """
            UPDATE computer_records SET
                client = ?, client_lower = ?, receipt = ?, receipt_lower = ?,
                dev_type = ?, dev_type_lower = ?, device = ?, device_lower = ?,
                serial = ?, serial_lower = ?, work = ?, work_lower = ?,
                date_str = ?, master = ?, master_lower = ?,
                ext_master = ?, ext_master_lower = ?, ext_payout = ?,
                cost = ?, total_rub = ?, our_revenue = ?, comment = ?, pending = ?
            WHERE id = ?
        """
        vals = (
            client, client.lower(), receipt, receipt.lower(),
            dev_type, dev_type.lower(), device, device.lower(),
            serial, serial.lower(), work, work.lower(),
            date_str, master, master.lower(),
            ext_master, ext_master.lower(), ext_payout,
            cost, total_rub, our_rev, comment, pending_val,
        )
        with self._connect() as conn:
            target_id = int(record_id or 0)
            cur = conn.execute(sql_set, vals + (target_id,)) if target_id > 0 else None
            if (cur is None or cur.rowcount == 0) and file_id and sheet_name and row_num >= 2:
                found = conn.execute(
                    """
                    SELECT id FROM computer_records
                    WHERE file_id = ? AND sheet_name = ? AND row_num = ?
                    ORDER BY pending DESC, id DESC LIMIT 1
                    """,
                    (file_id, sheet_name, row_num),
                ).fetchone()
                if found:
                    target_id = int(found["id"])
                    conn.execute(sql_set, vals + (target_id,))
            if device:
                self._upsert_catalog_device_locked(conn, device, add_count=1, overwrite_case=False)
            return target_id

    def get_computer_record_by_id(self, record_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM computer_records WHERE id = ?", (int(record_id),)).fetchone()
            return dict(row) if row else None

    def set_computer_records_billed_local(self, record_ids: List[int], billed: bool) -> None:
        if not record_ids:
            return
        placeholders = ",".join("?" for _ in record_ids)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE computer_records SET billed = ? WHERE id IN ({placeholders})",
                [1 if billed else 0] + [int(x) for x in record_ids],
            )

    def clear_computer_record_pending(
        self,
        local_id: int = 0,
        file_id: str = "",
        sheet_name: str = "",
        row_num: int = 0,
    ) -> None:
        with self._connect() as conn:
            updated = 0
            if int(local_id or 0) > 0:
                cur = conn.execute("UPDATE computer_records SET pending = 0 WHERE id = ?", (int(local_id),))
                updated = cur.rowcount
            if updated == 0 and file_id and sheet_name and 2 <= int(row_num or 0) < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE computer_records SET pending = 0 WHERE file_id = ? AND sheet_name = ? AND row_num = ?",
                    (file_id, sheet_name, int(row_num)),
                )

    def delete_local_computer_record(self, record_id: int, skip_trash: bool = False) -> Optional[Dict[str, Any]]:
        rec = self.resolve_computer_record(record_id=record_id)
        if not rec:
            return None
        rid = int(rec["id"])
        rn = int(rec.get("row_num") or 0)
        with self._connect() as conn:
            had_pending_create = conn.execute(
                "SELECT 1 FROM pending_ops WHERE local_record_id = ? AND op_type = 'add_computer_record' LIMIT 1",
                (rid,),
            ).fetchone()
            was_offline_only = bool(had_pending_create) or (rn >= OFFLINE_ROW_BASE) or (rn < 2)
            rec["_had_pending_create"] = bool(had_pending_create)
            rec["_was_offline_only"] = was_offline_only
            if not was_offline_only:
                first_edit = conn.execute(
                    """
                    SELECT payload_json FROM pending_ops
                    WHERE local_record_id = ? AND op_type = 'edit_computer_record'
                    ORDER BY id ASC LIMIT 1
                    """,
                    (rid,),
                ).fetchone()
                if first_edit is not None and first_edit["payload_json"]:
                    try:
                        pl_ed = json.loads(first_edit["payload_json"])
                        if isinstance(pl_ed, dict) and isinstance(pl_ed.get("expected"), dict) and pl_ed["expected"]:
                            rec["_cloud_expected"] = dict(pl_ed["expected"])
                    except Exception:
                        pass
            if not skip_trash:
                self._save_to_deleted_trash_locked(conn, "computer", rec)
            conn.execute("DELETE FROM computer_records WHERE id = ?", (rid,))
            if 2 <= rn < OFFLINE_ROW_BASE:
                conn.execute(
                    "UPDATE computer_records SET row_num = row_num - 1 WHERE file_id = ? AND sheet_name = ? AND row_num > ? AND row_num < ?",
                    (rec["file_id"], rec["sheet_name"], rn, OFFLINE_ROW_BASE),
                )
        return rec

    def update_pending_add_computer_payload(self, local_record_id: int, new_payload: Dict[str, Any]) -> bool:
        if int(local_record_id or 0) <= 0:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE pending_ops
                SET payload_json = ?
                WHERE local_record_id = ? AND op_type = 'add_computer_record'
                """,
                (json.dumps(new_payload, ensure_ascii=False), int(local_record_id)),
            )
            return int(cur.rowcount or 0) > 0

    def get_computer_distinct_sheets(self, file_id: str = "") -> List[str]:
        with self._connect() as conn:
            if file_id:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM computer_records WHERE file_id = ? ORDER BY is_archive ASC, sheet_name DESC",
                    (file_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT DISTINCT sheet_name FROM computer_records ORDER BY is_archive ASC, sheet_name DESC"
                ).fetchall()
            return [r["sheet_name"] for r in rows]

    def get_computer_sheet_records(
        self,
        file_id: str,
        sheet_name: str,
        query: str = "",
        chronological: bool = True,
        limit: int = 0,
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        clauses = ["file_id = ?", "sheet_name = ?"]
        params: List[Any] = [file_id, sheet_name]
        if q:
            like = f"%{q}%"
            clauses.append(
                "(client_lower LIKE ? OR receipt_lower LIKE ? OR dev_type_lower LIKE ? "
                "OR device_lower LIKE ? OR serial_lower LIKE ? OR work_lower LIKE ? "
                "OR master_lower LIKE ? OR ext_master_lower LIKE ? OR date_str LIKE ? "
                "OR cost LIKE ? OR LOWER(comment) LIKE ?)"
            )
            params.extend([like] * 11)
        where = " AND ".join(clauses)
        order_sql = "ORDER BY row_num ASC, id ASC" if chronological else "ORDER BY row_num DESC, id DESC"
        with self._connect() as conn:
            if limit and int(limit) > 0:
                sql = f"SELECT * FROM computer_records WHERE {where} ORDER BY row_num DESC, id DESC LIMIT ?"
                rows = [dict(r) for r in conn.execute(sql, params + [int(limit)]).fetchall()]
                if chronological:
                    rows.reverse()
                return rows
            sql = f"SELECT * FROM computer_records WHERE {where} {order_sql}"
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def count_computer_sheet_records(self, file_id: str, sheet_name: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM computer_records WHERE file_id = ? AND sheet_name = ?",
                (file_id, sheet_name),
            ).fetchone()
            return int(row[0] if row else 0)

    def search_computer_records(
        self,
        query: str = "",
        sheet_name: str = "",
        master_filter: str = "",
        only_comments: bool = False,
        limit: int = 1500,
    ) -> Tuple[List[Dict[str, Any]], int]:
        q = (query or "").strip().lower()
        mf = (master_filter or "").strip().lower()
        clauses = []
        params: List[Any] = []

        if sheet_name:
            clauses.append("sheet_name = ?")
            params.append(sheet_name)
        if mf:
            clauses.append("(master_lower LIKE ? OR ext_master_lower LIKE ?)")
            params.extend([f"%{mf}%", f"%{mf}%"])
        if only_comments:
            clauses.append("TRIM(COALESCE(comment, '')) != ''")

        order_prefix = ""
        order_params: List[Any] = []
        with self._connect() as conn:
            if q:
                q_terms = self._expand_query_aliases_locked(conn, q, include_models=False)
                like = f"%{q}%"
                or_parts = [
                    "serial_lower = ?",
                    "serial_lower LIKE ?",
                    "receipt_lower LIKE ?",
                    "dev_type_lower LIKE ?",
                    "device_lower LIKE ?",
                    "work_lower LIKE ?",
                    "master_lower LIKE ?",
                    "ext_master_lower LIKE ?",
                    "date_str LIKE ?",
                    "cost LIKE ?",
                    "LOWER(comment) LIKE ?",
                ]
                q_params: List[Any] = [q, like, like, like, like, like, like, like, like, like, like]
                for qt in q_terms:
                    or_parts.append("client_lower LIKE ?")
                    q_params.append(f"%{qt}%")
                clauses.append("(" + " OR ".join(or_parts) + ")")
                params.extend(q_params)
                order_prefix = "CASE WHEN serial_lower = ? THEN 0 WHEN serial_lower LIKE ? THEN 1 ELSE 2 END, "
                order_params = [q, f"{q}%"]

            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM computer_records {where_sql}", params
            ).fetchone()["cnt"]
            date_sort_sql, date_cutoff = self._date_sort_sql_and_cutoff()
            sql = (
                f"SELECT * FROM computer_records {where_sql} "
                f"ORDER BY {order_prefix}{date_sort_sql} DESC, is_archive ASC, row_num DESC, id DESC "
                f"LIMIT ?"
            )
            rows = [dict(r) for r in conn.execute(sql, params + order_params + [date_cutoff, int(limit)]).fetchall()]
            rows.reverse()
            return rows, int(total)

    def find_computer_history_by_serial(self, serial: str, limit: int = 25) -> List[Dict[str, Any]]:
        s = (serial or "").strip().lower()
        if not s:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM computer_records
                WHERE serial_lower = ?
                ORDER BY is_archive ASC, sheet_name DESC, row_num DESC, id DESC
                LIMIT ?
                """,
                (s, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_computer_stats(self) -> Dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM computer_records").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM computer_records WHERE is_archive = 0").fetchone()[0]
            archive = conn.execute("SELECT COUNT(*) FROM computer_records WHERE is_archive = 1").fetchone()[0]
            return {"total": int(total), "active": int(active), "archive": int(archive)}

    def get_computer_records_for_reports(self, file_id: str = "") -> List[Dict[str, Any]]:
        fid = (file_id or "").strip()
        with self._connect() as conn:
            if fid:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           client, receipt, dev_type, device, serial, work, date_str,
                           master, ext_master, ext_payout, cost, total_rub, our_revenue, comment, billed, pending
                    FROM computer_records
                    WHERE file_id = ?
                    """,
                    (fid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, file_id, file_name, sheet_name, row_num, is_archive,
                           client, receipt, dev_type, device, serial, work, date_str,
                           master, ext_master, ext_payout, cost, total_rub, our_revenue, comment, billed, pending
                    FROM computer_records
                    """
                ).fetchall()
        return [dict(r) for r in rows]

    def get_active_year_computer_records(self, active_sheet: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM computer_records
                WHERE sheet_name = ?
                ORDER BY row_num ASC, id ASC
                """,
                (str(active_sheet or "Компьютеры"),),
            ).fetchall()
            return [dict(r) for r in rows]
