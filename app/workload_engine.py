import math
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests
from PySide6.QtCore import QThread, Signal

from app.cache_db import CacheDB
from app.config import AppConfig

DEFAULT_WORKLOAD_SETTINGS: Dict[str, Any] = {
    "work_start_min": 9 * 60,        # 09:00
    "work_end_min": 18 * 60,         # 18:00
    "lunch_1_start": 12 * 60,        # 12:00
    "lunch_1_end": 13 * 60,          # 13:00
    "lunch_2_start": 14 * 60,        # 14:00
    "lunch_2_end": 15 * 60,          # 15:00
    "lunch_speed_factor": 0.75,      # -25% capacity during lunch windows (12-13, 14-15)
    "preholiday_cut_min": 60,        # -1 hour on official shortened pre-holiday workdays
    "green_day_limit": 60,           # <= 60 carts/day -> green (norm)
    "orange_day_limit": 80,          # 61..99 carts/day -> orange (above norm, reference 80)
    "red_day_limit": 100,            # 100..120 carts/day -> red + "НАДО СОГЛАСОВАТЬ!"
    "hard_day_limit": 120,           # > 120 carts/day -> hard ceiling (impossible)
}

WORKLOAD_ADMIN_PASSWORD = "55555"

_FALLBACK_RU_HOLIDAYS = {
    (1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8),
    (2, 23),
    (3, 8),
    (5, 1), (5, 9),
    (6, 12),
    (11, 4),
}

_WEEKDAY_SHORT_RU = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
_MONTH_GEN_RU = (
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


def fmt_hhmm(minutes_from_midnight: float) -> str:
    m = max(0, int(round(float(minutes_from_midnight))))
    hh = (m // 60) % 24
    mm = m % 60
    return f"{hh:02d}:{mm:02d}"


def parse_iso_date(s: str) -> Optional[date]:
    try:
        parts = str(s or "").strip().split("-")
        if len(parts) == 3:
            return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except Exception:
        pass
    return None


def _parse_created_on_date_minutes(created_at: str, target_date: date) -> Optional[float]:
    """If created_at timestamp falls on target_date, returns minutes from midnight; otherwise None."""
    s = str(created_at or "").strip()
    if len(s) < 16:
        return None
    d_part = parse_iso_date(s[:10])
    if d_part != target_date:
        return None
    try:
        t_parts = s[11:16].split(":")
        return float(int(t_parts[0]) * 60 + int(t_parts[1]))
    except Exception:
        return None


def format_day_column_title(d: date, today: date) -> str:
    wd = _WEEKDAY_SHORT_RU[d.weekday()]
    ds = f"{d.day:02d}.{d.month:02d}"
    if d == today:
        return f"Сегодня, {wd} {ds}"
    if d == today + timedelta(days=1):
        return f"Завтра, {wd} {ds}"
    return f"{wd} {ds}"


def format_date_long_ru(d: date) -> str:
    wd = _WEEKDAY_SHORT_RU[d.weekday()]
    return f"{wd}, {d.day} {_MONTH_GEN_RU[d.month]} {d.year}"


def load_workload_settings(config: Optional[AppConfig]) -> Dict[str, Any]:
    res = dict(DEFAULT_WORKLOAD_SETTINGS)
    if config is None:
        return res
    saved = config.get("workload_settings")
    if isinstance(saved, dict):
        for k, dv in DEFAULT_WORKLOAD_SETTINGS.items():
            if k in saved:
                try:
                    if isinstance(dv, float):
                        res[k] = float(saved[k])
                    else:
                        res[k] = int(saved[k])
                except Exception:
                    pass
    res["work_start_min"] = max(6 * 60, min(12 * 60, int(res["work_start_min"])))
    res["work_end_min"] = max(res["work_start_min"] + 120, min(23 * 60, int(res["work_end_min"])))
    res["lunch_speed_factor"] = max(0.25, min(1.0, float(res["lunch_speed_factor"])))
    res["preholiday_cut_min"] = max(0, min(120, int(res["preholiday_cut_min"])))
    res["green_day_limit"] = max(10, min(300, int(res["green_day_limit"])))
    res["orange_day_limit"] = max(res["green_day_limit"] + 5, min(400, int(res["orange_day_limit"])))
    res["red_day_limit"] = max(res["orange_day_limit"] + 5, min(500, int(res["red_day_limit"])))
    res["hard_day_limit"] = max(res["red_day_limit"] + 5, min(600, int(res["hard_day_limit"])))
    return res


def save_workload_settings(config: Optional[AppConfig], settings: Dict[str, Any]) -> None:
    if config is None:
        return
    clean = {}
    for k, dv in DEFAULT_WORKLOAD_SETTINGS.items():
        if k in settings:
            clean[k] = float(settings[k]) if isinstance(dv, float) else int(settings[k])
        else:
            clean[k] = dv
    config.set("workload_settings", clean)


# ==================== PRODUCTION CALENDAR (RU, isdayoff.ru + offline fallback) ====================
class ProductionCalendarCache:
    """
    Caches official Russian production calendar codes per year in SQLite meta (`ru_cal_YYYY`).
    isdayoff.ru codes (pre=1):
      '0' = normal workday
      '1' = non-working weekend / public holiday
      '2' = shortened pre-holiday workday (-1 hour)
      '4' = working weekend
    """

    def __init__(self, cache_db: Optional[CacheDB] = None):
        self._cache_db = cache_db
        self._year_codes: Dict[int, str] = {}

    def _load_year_from_db(self, year: int) -> str:
        if year in self._year_codes:
            return self._year_codes[year]
        raw = ""
        if self._cache_db is not None:
            try:
                raw = str(self._cache_db.get_meta(f"ru_cal_{year}", "") or "").strip()
            except Exception:
                raw = ""
        expected_len = 366 if _is_leap_year(year) else 365
        if len(raw) == expected_len and all(ch in "0124" for ch in raw):
            self._year_codes[year] = raw
            return raw
        self._year_codes[year] = ""
        return ""

    def set_year_codes(self, year: int, codes: str) -> bool:
        expected_len = 366 if _is_leap_year(year) else 365
        clean = str(codes or "").strip()
        if len(clean) != expected_len or not all(ch in "0124" for ch in clean):
            return False
        self._year_codes[year] = clean
        if self._cache_db is not None:
            try:
                self._cache_db.set_meta(f"ru_cal_{year}", clean)
            except Exception:
                pass
        return True

    def has_cached_year(self, year: int) -> bool:
        return bool(self._load_year_from_db(year))

    def day_code(self, d: date) -> str:
        codes = self._load_year_from_db(d.year)
        if codes:
            idx = d.timetuple().tm_yday - 1
            if 0 <= idx < len(codes):
                return codes[idx]
        if d.weekday() >= 5 or (d.month, d.day) in _FALLBACK_RU_HOLIDAYS:
            return "1"
        return "0"

    def is_workday(self, d: date) -> bool:
        return self.day_code(d) != "1"

    def is_short_day(self, d: date) -> bool:
        return self.day_code(d) == "2"

    def next_workday(self, d: date, include_self: bool = True) -> date:
        cur = d if include_self else (d + timedelta(days=1))
        for _ in range(30):
            if self.is_workday(cur):
                return cur
            cur += timedelta(days=1)
        return cur

    def prev_workday(self, d: date, include_self: bool = False) -> date:
        cur = d if include_self else (d - timedelta(days=1))
        for _ in range(30):
            if self.is_workday(cur):
                return cur
            cur -= timedelta(days=1)
        return cur

    def shift_workdays(self, base: date, delta_workdays: int) -> date:
        cur = self.next_workday(base, include_self=True)
        if delta_workdays == 0:
            return cur
        step = 1 if delta_workdays > 0 else -1
        rem = abs(delta_workdays)
        while rem > 0:
            cur += timedelta(days=step)
            if self.is_workday(cur):
                rem -= 1
        return cur

    def collect_workdays_from(self, start: date, count: int = 5) -> List[date]:
        out: List[date] = []
        cur = self.next_workday(start, include_self=True)
        while len(out) < count:
            if self.is_workday(cur):
                out.append(cur)
            cur += timedelta(days=1)
        return out

    def collect_workdays_centered(self, center: date, before: int = 2, after: int = 2) -> List[date]:
        c = self.next_workday(center, include_self=True)
        left: List[date] = []
        cur = c
        while len(left) < before:
            cur = self.prev_workday(cur, include_self=False)
            left.append(cur)
        left.reverse()
        right: List[date] = []
        cur = c
        while len(right) < after:
            cur = self.next_workday(cur, include_self=False)
            right.append(cur)
        return left + [c] + right


def _is_leap_year(y: int) -> bool:
    return (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)


class CalendarFetchThread(QThread):
    """Background worker that downloads official RU production calendar from isdayoff.ru (once per year)."""

    calendar_updated = Signal(int)

    def __init__(self, cal_cache: ProductionCalendarCache, years: List[int], force: bool = False, parent=None):
        super().__init__(parent)
        self._cal_cache = cal_cache
        self._years = sorted({int(y) for y in (years or [])})
        self._force = bool(force)

    def run(self) -> None:
        updated_cnt = 0
        headers = {"User-Agent": "X-Service-Workload/1.0"}
        for yr in self._years:
            if not self._force and self._cal_cache.has_cached_year(yr):
                continue
            try:
                url = f"https://isdayoff.ru/api/getdata?year={yr}&cc=ru&pre=1"
                resp = requests.get(url, headers=headers, timeout=(6, 10))
                if resp.status_code == 200:
                    body = (resp.text or "").strip()
                    if self._cal_cache.set_year_codes(yr, body):
                        updated_cnt += 1
            except Exception:
                pass
        if updated_cnt > 0:
            self.calendar_updated.emit(updated_cnt)


# ==================== LOCAL SQLITE STORAGE + SYNC MERGE (cache.db -> workload_entries) ====================
class WorkloadStore:
    """Self-contained SQLite repository inside existing cache.db with LWW sync & offline queue deduplication."""

    def __init__(self, cache_db: CacheDB):
        self._cache_db = cache_db
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        return self._cache_db._connect()

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS workload_entries (
                    entry_uid TEXT PRIMARY KEY,
                    work_date TEXT NOT NULL,
                    start_min INTEGER NOT NULL DEFAULT 540,
                    client TEXT NOT NULL DEFAULT '',
                    qty INTEGER NOT NULL DEFAULT 1,
                    comment TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT '',
                    updated_ts REAL NOT NULL DEFAULT 0,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_workload_date ON workload_entries(work_date, start_min);
                """
            )
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(workload_entries)").fetchall()}
            if "updated_ts" not in cols:
                conn.execute("ALTER TABLE workload_entries ADD COLUMN updated_ts REAL NOT NULL DEFAULT 0")

    def list_entries(self, min_date: Optional[date] = None, max_date: Optional[date] = None) -> List[Dict[str, Any]]:
        clauses = ["deleted = 0"]
        params: List[Any] = []
        if min_date is not None:
            clauses.append("work_date >= ?")
            params.append(min_date.isoformat())
        if max_date is not None:
            clauses.append("work_date <= ?")
            params.append(max_date.isoformat())
        sql = (
            "SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, updated_ts, deleted "
            f"FROM workload_entries WHERE {' AND '.join(clauses)} "
            "ORDER BY work_date ASC, created_at ASC, start_min ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def list_all_for_sync(self, limit: int = 500) -> List[Dict[str, Any]]:
        cutoff = (date.today() - timedelta(days=45)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, updated_ts, deleted
                FROM workload_entries
                WHERE work_date >= ?
                ORDER BY work_date ASC, start_min ASC, created_at ASC
                LIMIT ?
                """,
                (cutoff, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_entry(
        self,
        work_date: date,
        start_min: int,
        client: str,
        qty: int,
        comment: str = "",
        entry_uid: str = "",
    ) -> Dict[str, Any]:
        uid = str(entry_uid or "").strip() or uuid.uuid4().hex[:16]
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        now_ts = time.time()
        rec = {
            "entry_uid": uid,
            "work_date": work_date.isoformat(),
            "start_min": int(start_min),
            "client": str(client or "").strip() or "Физ. лицо",
            "qty": max(1, int(qty or 1)),
            "comment": str(comment or "").strip(),
            "created_at": now_s,
            "updated_at": now_s,
            "updated_ts": now_ts,
            "deleted": 0,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workload_entries (
                    entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, updated_ts, deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(entry_uid) DO UPDATE SET
                    work_date = excluded.work_date,
                    start_min = excluded.start_min,
                    client = excluded.client,
                    qty = excluded.qty,
                    comment = excluded.comment,
                    updated_at = excluded.updated_at,
                    updated_ts = excluded.updated_ts,
                    deleted = 0
                """,
                (
                    rec["entry_uid"], rec["work_date"], rec["start_min"], rec["client"],
                    rec["qty"], rec["comment"], rec["created_at"], rec["updated_at"], rec["updated_ts"],
                ),
            )
        return rec

    def update_entry(
        self,
        entry_uid: str,
        work_date: date,
        start_min: int,
        client: str,
        qty: int,
        comment: str = "",
    ) -> Optional[Dict[str, Any]]:
        uid = str(entry_uid or "").strip()
        if not uid:
            return None
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        now_ts = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE workload_entries SET
                    work_date = ?, start_min = ?, client = ?, qty = ?, comment = ?,
                    updated_at = ?, updated_ts = ?, deleted = 0
                WHERE entry_uid = ?
                """,
                (
                    work_date.isoformat(),
                    int(start_min),
                    str(client or "").strip() or "Физ. лицо",
                    max(1, int(qty or 1)),
                    str(comment or "").strip(),
                    now_s,
                    now_ts,
                    uid,
                ),
            )
            row = conn.execute(
                "SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, updated_ts, deleted "
                "FROM workload_entries WHERE entry_uid = ?",
                (uid,),
            ).fetchone()
        return dict(row) if row is not None else None

    def delete_entry(self, entry_uid: str) -> Optional[Dict[str, Any]]:
        uid = str(entry_uid or "").strip()
        if not uid:
            return None
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        now_ts = time.time()
        with self._connect() as conn:
            conn.execute(
                "UPDATE workload_entries SET deleted = 1, updated_at = ?, updated_ts = ? WHERE entry_uid = ?",
                (now_s, now_ts, uid),
            )
            row = conn.execute(
                "SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, updated_ts, deleted "
                "FROM workload_entries WHERE entry_uid = ?",
                (uid,),
            ).fetchone()
        return dict(row) if row is not None else None

    def upsert_remote_entry(self, entry: Dict[str, Any]) -> bool:
        return self.merge_remote_entries([entry]) > 0

    def merge_remote_entries(self, remote_entries: List[Dict[str, Any]]) -> int:
        if not remote_entries:
            return 0
        applied = 0
        with self._connect() as conn:
            for r in remote_entries:
                if not isinstance(r, dict):
                    continue
                uid = str(r.get("entry_uid") or "").strip()
                wdate = str(r.get("work_date") or "").strip()
                if not uid or not parse_iso_date(wdate):
                    continue
                r_ts = float(r.get("updated_ts") or 0.0)
                r_upd = str(r.get("updated_at") or "").strip()
                r_del = 1 if r.get("deleted") else 0
                cur = conn.execute(
                    "SELECT updated_ts, updated_at, deleted, work_date, start_min, client, qty, comment "
                    "FROM workload_entries WHERE entry_uid = ?",
                    (uid,),
                ).fetchone()
                should_write = False
                if cur is None:
                    should_write = True
                else:
                    l_ts = float(cur["updated_ts"] or 0.0)
                    l_upd = str(cur["updated_at"] or "").strip()
                    if r_ts > l_ts + 1e-6:
                        should_write = True
                    elif abs(r_ts - l_ts) <= 1e-6 and r_upd > l_upd:
                        should_write = True
                    elif r_ts == 0.0 and l_ts == 0.0 and r_upd >= l_upd and (
                        int(cur["deleted"] or 0) != r_del
                        or int(cur["qty"] or 0) != max(1, int(r.get("qty") or 1))
                        or int(cur["start_min"] or 0) != int(r.get("start_min") or 540)
                        or str(cur["work_date"] or "") != wdate
                    ):
                        should_write = True
                if should_write:
                    conn.execute(
                        """
                        INSERT INTO workload_entries (
                            entry_uid, work_date, start_min, client, qty, comment,
                            created_at, updated_at, updated_ts, deleted
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(entry_uid) DO UPDATE SET
                            work_date = excluded.work_date,
                            start_min = excluded.start_min,
                            client = excluded.client,
                            qty = excluded.qty,
                            comment = excluded.comment,
                            updated_at = excluded.updated_at,
                            updated_ts = excluded.updated_ts,
                            deleted = excluded.deleted
                        """,
                        (
                            uid,
                            wdate,
                            int(r.get("start_min") or 540),
                            str(r.get("client") or "").strip() or "Физ. лицо",
                            max(1, int(r.get("qty") or 1)),
                            str(r.get("comment") or "").strip(),
                            str(r.get("created_at") or r_upd or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                            r_upd or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            r_ts,
                            r_del,
                        ),
                    )
                    applied += 1
        return applied

    def replace_pending_workload_sync(self, main_file_id: str, main_file_name: str) -> None:
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with self._connect() as conn:
            conn.execute("DELETE FROM pending_ops WHERE op_type = 'sync_workload'")
            conn.execute(
                """
                INSERT INTO pending_ops (op_type, file_id, file_name, sheet_name, local_record_id, payload_json, created_at)
                VALUES ('sync_workload', ?, ?, '_Загруженность', 0, '{}', ?)
                """,
                (str(main_file_id or ""), str(main_file_name or ""), now_str),
            )

    def has_pending_workload_sync(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM pending_ops WHERE op_type = 'sync_workload'").fetchone()[0]
            return int(cnt) > 0


# ==================== FIXED-DEADLINE 60/80/100/120 ENGINE (NO OVERFLOW, IMMOVABLE ORDERS) ====================
def build_effective_segments(
    d: date,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> List[Tuple[float, float, float]]:
    """
    Piecewise effective-speed segments for date `d`:
      [(start_min, end_min, speed_factor), ...]
    Normal hours = 1.0, lunch hours (12:00-13:00 and 14:00-15:00) = 0.75 (-25%).
    Returns [] on weekends & RU public holidays.
    """
    if not cal.is_workday(d):
        return []
    ws = float(settings["work_start_min"])
    we = float(settings["work_end_min"])
    if cal.is_short_day(d):
        we = max(ws + 60.0, we - float(settings.get("preholiday_cut_min", 60)))

    lunch_factor = float(settings["lunch_speed_factor"])
    l1_s, l1_e = float(settings["lunch_1_start"]), float(settings["lunch_1_end"])
    l2_s, l2_e = float(settings["lunch_2_start"]), float(settings["lunch_2_end"])

    cuts = {ws, we}
    for p in (l1_s, l1_e, l2_s, l2_e):
        if ws < p < we:
            cuts.add(p)
    pts = sorted(cuts)

    segs: List[Tuple[float, float, float]] = []
    for a, b in zip(pts, pts[1:]):
        if b - a <= 1e-6:
            continue
        mid = (a + b) / 2.0
        in_lunch = (l1_s <= mid <= l1_e and l1_e > l1_s) or (l2_s <= mid <= l2_e and l2_e > l2_s)
        segs.append((a, b, lunch_factor if in_lunch else 1.0))
    return segs


def build_day_power_segments(
    d: date,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> List[Tuple[float, float, float]]:
    """Alias kept for UI shortened-day helper."""
    return build_effective_segments(d, cal, settings)


def full_standard_day_eff_minutes(settings: Dict[str, Any]) -> float:
    """Effective minutes in a standard non-shortened workday (default 09-18 w/ -25% lunch = 510.0 eff. min)."""
    ws = float(settings["work_start_min"])
    we = float(settings["work_end_min"])
    lunch_factor = float(settings["lunch_speed_factor"])
    l1_s, l1_e = float(settings["lunch_1_start"]), float(settings["lunch_1_end"])
    l2_s, l2_e = float(settings["lunch_2_start"]), float(settings["lunch_2_end"])
    cuts = {ws, we}
    for p in (l1_s, l1_e, l2_s, l2_e):
        if ws < p < we:
            cuts.add(p)
    pts = sorted(cuts)
    total = 0.0
    for a, b in zip(pts, pts[1:]):
        mid = (a + b) / 2.0
        in_lunch = (l1_s <= mid <= l1_e and l1_e > l1_s) or (l2_s <= mid <= l2_e and l2_e > l2_s)
        total += (b - a) * (lunch_factor if in_lunch else 1.0)
    return max(60.0, total)


def effective_minutes_between(
    d: date,
    t1: float,
    t2: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> float:
    if t2 <= t1:
        return 0.0
    total = 0.0
    for a, b, spd in build_effective_segments(d, cal, settings):
        lo = max(a, float(t1))
        hi = min(b, float(t2))
        if hi > lo:
            total += (hi - lo) * spd
    return total


def advance_effective_minutes(
    d: date,
    start_min: float,
    eff_dur: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> float:
    segs = build_effective_segments(d, cal, settings)
    if not segs:
        return float(start_min)
    cur = max(segs[0][0], float(start_min))
    rem = max(0.0, float(eff_dur))
    for a, b, spd in segs:
        if b <= cur + 1e-6:
            continue
        seg_a = max(a, cur)
        avail = (b - seg_a) * spd
        if rem <= avail + 1e-6:
            return seg_a + (rem / spd)
        rem -= avail
        cur = b
    return segs[-1][1]


def eff_minutes_per_green_cartridge(settings: Dict[str, Any]) -> float:
    e_full = full_standard_day_eff_minutes(settings)
    g_lim = float(max(1, int(settings.get("green_day_limit", 60))))
    return e_full / g_lim


def interval_green_cartridges(
    d: date,
    t1: float,
    t2: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> int:
    """Exact integer number of cartridges that fit at GREEN norm (60/day) inside [t1, t2]."""
    eff = effective_minutes_between(d, t1, t2, cal, settings)
    per_cart = eff_minutes_per_green_cartridge(settings)
    return max(0, int(math.floor((eff / per_cart) + 1e-6)))


def interval_hard_cartridges(
    d: date,
    t1: float,
    t2: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> int:
    """Exact integer ceiling of cartridges (120/day) inside [t1, t2]."""
    eff = effective_minutes_between(d, t1, t2, cal, settings)
    e_full = full_standard_day_eff_minutes(settings)
    h_lim = float(max(1, int(settings.get("hard_day_limit", 120))))
    return max(0, int(math.floor((eff / e_full) * h_lim + 1e-6)))


def resolve_execution_target(
    picked_date: date,
    picked_min: int,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> Tuple[date, int, bool]:
    """
    If picked_min <= work_start_min (e.g. 09:00), execution automatically shifts to the
    previous working day up to its end of day (18:00, or 17:00 on pre-holiday short day).
    Returns: (exec_date, exec_due_min, rolled_to_prev_day)
    """
    ws = int(settings["work_start_min"])
    if int(picked_min) <= ws:
        prev_d = cal.prev_workday(picked_date, include_self=False)
        p_segs = build_effective_segments(prev_d, cal, settings)
        end_m = int(round(p_segs[-1][1])) if p_segs else int(settings["work_end_min"])
        return prev_d, end_m, True
    return picked_date, int(picked_min), False


def _severity_for_density(density: float, settings: Dict[str, Any]) -> str:
    g_lim = float(settings.get("green_day_limit", 60))
    r_lim = float(settings.get("red_day_limit", 100))
    if density >= r_lim - 1e-6:
        return "red"
    if density > g_lim + 1e-6:
        return "orange"
    return "green"


def _layout_single_day(
    d: date,
    day_entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Places all entries belonging to day `d` into clean, non-overlapping full-width blocks:
      - Processed in chronological `created_at` order so already-agreed orders are NEVER shifted past their deadline!
      - Never overflows to another day.
      - Eliminates micro-gaps smaller than 1 green cartridge (< 8.5 eff. min).
      - Colors blocks according to 60 (green) / 80 (orange) / 100..120 (red).
    """
    segs = build_effective_segments(d, cal, settings)
    if not segs or not day_entries:
        return []

    ws = segs[0][0]
    we = segs[-1][1]
    e_full = full_standard_day_eff_minutes(settings)
    per_cart = eff_minutes_per_green_cartridge(settings)
    g_lim = float(settings.get("green_day_limit", 60))
    r_lim = float(settings.get("red_day_limit", 100))

    # Chronological order of agreement! Older agreed orders claim their space first.
    ordered = sorted(
        day_entries,
        key=lambda e: (str(e.get("created_at") or ""), str(e.get("entry_uid") or "")),
    )

    # Each group in `groups` owns a fixed non-overlapping interval [g_start, g_end] with g_end <= due_min
    groups: List[Dict[str, Any]] = []

    for entry in ordered:
        uid = str(entry.get("entry_uid") or "")
        qty = max(1, int(entry.get("qty") or 1))
        raw_m = float(entry.get("start_min") or we)
        # Safe compatibility for legacy entries saved at 09:00 from v0.1.56/v0.1.57
        if raw_m <= ws + 1.0:
            due_min = min(we, advance_effective_minutes(d, ws, qty * per_cart, cal, settings))
            if due_min <= ws + 5.0:
                due_min = we
        else:
            due_min = max(ws + 15.0, min(we, raw_m))

        cr_min = _parse_created_on_date_minutes(str(entry.get("created_at") or ""), d)
        floor_min = ws
        if cr_min is not None and ws < cr_min < due_min:
            if effective_minutes_between(d, cr_min, due_min, cal, settings) >= per_cart:
                floor_min = cr_min

        groups.sort(key=lambda g: g["g_start"])

        # Find latest group finishing at or before due_min
        prev_grp: Optional[Dict[str, Any]] = None
        next_grp: Optional[Dict[str, Any]] = None
        covering_grp: Optional[Dict[str, Any]] = None
        for g in groups:
            if g["g_start"] + 0.5 < due_min < g["g_end"] - 0.5:
                covering_grp = g
                break
            if g["g_end"] <= due_min + 0.5:
                prev_grp = g
            elif next_grp is None and g["g_start"] >= due_min - 0.5:
                next_grp = g

        # Legacy safety: if an old record somehow overlaps an existing interval, attach cleanly to it
        if covering_grp is not None:
            covering_grp["entries"].append(
                {
                    "entry_uid": uid,
                    "client": str(entry.get("client") or "Физ. лицо"),
                    "qty": qty,
                    "comment": str(entry.get("comment") or ""),
                    "due_min": due_min,
                }
            )
            continue

        gap_start = max(floor_min, prev_grp["g_end"] if prev_grp is not None else ws)
        eff_free = effective_minutes_between(d, gap_start, due_min, cal, settings)
        need_eff = float(qty) * per_cart

        # Check if we should merge into same-deadline group right below due_min
        same_due_prev = (
            prev_grp is not None
            and abs(float(prev_grp["due_min"]) - due_min) <= 1.0
        )

        if eff_free >= per_cart - 1e-6:
            if need_eff <= eff_free + 1e-6:
                b_start = gap_start
                b_end = advance_effective_minutes(d, b_start, need_eff, cal, settings)
                # Eliminate micro-gap < 1 cartridge to due_min or next block or day end
                if effective_minutes_between(d, b_end, due_min, cal, settings) < per_cart - 1e-6:
                    b_end = due_min
                if next_grp is not None and effective_minutes_between(d, b_end, next_grp["g_start"], cal, settings) < per_cart - 1e-6:
                    b_end = next_grp["g_start"]
                if next_grp is None and effective_minutes_between(d, b_end, we, cal, settings) < per_cart - 1e-6:
                    b_end = we
                groups.append(
                    {
                        "g_start": b_start,
                        "g_end": b_end,
                        "due_min": due_min,
                        "entries": [
                            {
                                "entry_uid": uid,
                                "client": str(entry.get("client") or "Физ. лицо"),
                                "qty": qty,
                                "comment": str(entry.get("comment") or ""),
                                "due_min": due_min,
                            }
                        ],
                    }
                )
            else:
                # Exceeds green norm of [gap_start, due_min]
                win_density = (float(qty) / max(1e-6, eff_free)) * e_full
                if same_due_prev and win_density > float(settings.get("hard_day_limit", 120)) + 1e-6:
                    # Share the full same-deadline cluster [prev_grp.g_start .. due_min]
                    prev_grp["g_end"] = due_min
                    prev_grp["entries"].append(
                        {
                            "entry_uid": uid,
                            "client": str(entry.get("client") or "Физ. лицо"),
                            "qty": qty,
                            "comment": str(entry.get("comment") or ""),
                            "due_min": due_min,
                        }
                    )
                else:
                    # Fills the entire free gap [gap_start, due_min] cleanly in orange/red without moving prev_grp!
                    b_end = due_min
                    if next_grp is not None and effective_minutes_between(d, b_end, next_grp["g_start"], cal, settings) < per_cart - 1e-6:
                        b_end = next_grp["g_start"]
                    groups.append(
                        {
                            "g_start": gap_start,
                            "g_end": b_end,
                            "due_min": due_min,
                            "entries": [
                                {
                                    "entry_uid": uid,
                                    "client": str(entry.get("client") or "Физ. лицо"),
                                    "qty": qty,
                                    "comment": str(entry.get("comment") or ""),
                                    "due_min": due_min,
                                }
                            ],
                        }
                    )
        else:
            # No free gap >= 1 cart before due_min: merge with same-deadline prev_grp (e.g. adding 61..120 to 18:00)
            if same_due_prev:
                prev_grp["g_end"] = max(prev_grp["g_end"], due_min)
                prev_grp["entries"].append(
                    {
                        "entry_uid": uid,
                        "client": str(entry.get("client") or "Физ. лицо"),
                        "qty": qty,
                        "comment": str(entry.get("comment") or ""),
                        "due_min": due_min,
                    }
                )
            elif prev_grp is not None:
                prev_grp["entries"].append(
                    {
                        "entry_uid": uid,
                        "client": str(entry.get("client") or "Физ. лицо"),
                        "qty": qty,
                        "comment": str(entry.get("comment") or ""),
                        "due_min": due_min,
                    }
                )
            else:
                groups.append(
                    {
                        "g_start": ws,
                        "g_end": max(ws + 15.0, due_min),
                        "due_min": due_min,
                        "entries": [
                            {
                                "entry_uid": uid,
                                "client": str(entry.get("client") or "Физ. лицо"),
                                "qty": qty,
                                "comment": str(entry.get("comment") or ""),
                                "due_min": due_min,
                            }
                        ],
                    }
                )

    # Final micro-gap cleanup between consecutive groups and day end
    groups.sort(key=lambda g: g["g_start"])
    for idx in range(len(groups) - 1):
        g_cur = groups[idx]
        g_nxt = groups[idx + 1]
        if g_nxt["g_start"] > g_cur["g_end"]:
            if effective_minutes_between(d, g_cur["g_end"], g_nxt["g_start"], cal, settings) < per_cart - 1e-6:
                g_cur["g_end"] = g_nxt["g_start"]
    if groups and we > groups[-1]["g_end"]:
        if effective_minutes_between(d, groups[-1]["g_end"], we, cal, settings) < per_cart - 1e-6:
            groups[-1]["g_end"] = we

    # Flatten groups into visual blocks with exact non-overlapping boundaries and 60/80/100/120 colors
    out_blocks: List[Dict[str, Any]] = []
    day_cum_qty = 0

    for g in groups:
        g_start = float(g["g_start"])
        g_end = float(g["g_end"])
        g_eff = max(1e-6, effective_minutes_between(d, g_start, g_end, cal, settings))
        g_entries = g["entries"]
        g_total_qty = sum(int(x["qty"]) for x in g_entries)

        cur_t = g_start
        grp_cum_qty = 0
        for e_idx, item in enumerate(g_entries):
            q = int(item["qty"])
            grp_cum_qty += q
            day_cum_qty += q

            if e_idx == len(g_entries) - 1:
                seg_end = g_end
            else:
                share_eff = g_eff * (float(q) / float(max(1, g_total_qty)))
                seg_end = min(g_end, advance_effective_minutes(d, cur_t, share_eff, cal, settings))

            # Color uses the stricter of:
            #  1) cumulative density inside this window/group (60 green / 61-99 orange / >=100 red)
            #  2) cumulative total cartridges on this day (60 green / 61-99 orange / >=100 red)
            win_cum_density = (float(grp_cum_qty) / g_eff) * e_full
            eff_load = max(win_cum_density, float(day_cum_qty))
            sev = _severity_for_density(eff_load, settings)

            out_blocks.append(
                {
                    "entry_uid": item["entry_uid"],
                    "client": item["client"],
                    "qty_total": q,
                    "qty_part": q,
                    "comment": item["comment"],
                    "start_min": cur_t,
                    "end_min": max(cur_t + 1.0, seg_end),
                    "due_min": float(item["due_min"]),
                    "real_start_min": cur_t,
                    "real_end_min": max(cur_t + 1.0, seg_end),
                    "severity": sev,
                    "day_cum_qty": day_cum_qty,
                    "is_continued_next": False,
                    "is_continuation": False,
                }
            )
            cur_t = seg_end

    return out_blocks


def compute_schedule(
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
) -> Tuple[Dict[date, List[Dict[str, Any]]], Dict[str, Tuple[date, float, date, float, bool]]]:
    """
    Computes strictly per-day non-overlapping schedules (ZERO cross-day overflow!).
    Returns:
      - segments_by_date: {date: [block_dict, ...]}
      - entry_spans: {entry_uid: (d, start_min, d, end_min, False)}
    """
    by_day: Dict[date, List[Dict[str, Any]]] = {}
    for e in entries:
        if exclude_uid and str(e.get("entry_uid") or "") == exclude_uid:
            continue
        d = parse_iso_date(str(e.get("work_date") or ""))
        if d is None or not cal.is_workday(d):
            continue
        by_day.setdefault(d, []).append(e)

    segments_by_date: Dict[date, List[Dict[str, Any]]] = {}
    entry_spans: Dict[str, Tuple[date, float, date, float, bool]] = {}

    for d_key, d_list in by_day.items():
        blocks = _layout_single_day(d_key, d_list, cal, settings)
        if blocks:
            segments_by_date[d_key] = blocks
            for b in blocks:
                entry_spans[b["entry_uid"]] = (d_key, float(b["start_min"]), d_key, float(b["end_min"]), False)

    return segments_by_date, entry_spans


def compute_day_free_gaps(
    d: date,
    day_segments: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Returns clean free white intervals on date `d` that fit AT LEAST 1 cartridge (no micro-gaps!).
    Hover capacity matches `check_slot_availability` 1-to-1!
    """
    segs = build_effective_segments(d, cal, settings)
    if not segs:
        return []
    ws = segs[0][0]
    we = segs[-1][1]

    min_t = ws
    if now_dt is not None:
        if d < now_dt.date():
            return []
        if d == now_dt.date():
            now_m = now_dt.hour * 60.0 + now_dt.minute
            min_t = max(ws, now_m)
            if min_t >= we - 1.0:
                return []

    busy = sorted(
        [(float(s["start_min"]), float(s["end_min"])) for s in (day_segments or [])],
        key=lambda x: x[0],
    )
    gaps: List[Dict[str, Any]] = []
    cur = min_t
    for bs, be in busy:
        if be <= cur:
            continue
        if bs > cur:
            cap = interval_green_cartridges(d, cur, bs, cal, settings)
            if cap >= 1:
                gaps.append({"start_min": cur, "end_min": bs, "approx_qty": cap})
        cur = max(cur, be)
    if we > cur:
        cap = interval_green_cartridges(d, cur, we, cal, settings)
        if cap >= 1:
            gaps.append({"start_min": cur, "end_min": we, "approx_qty": cap})
    return gaps


def _find_earliest_free_deadline(
    d: date,
    qty: int,
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
    now_dt: Optional[datetime] = None,
    min_search_min: int = 0,
) -> Tuple[date, int]:
    """Finds the earliest workday and deadline minute (15-min step) where `qty` fits without blocking."""
    now_cur = now_dt or datetime.now()
    cur_d = cal.next_workday(d, include_self=True)
    for day_offset in range(14):
        segs = build_effective_segments(cur_d, cal, settings)
        if not segs:
            cur_d = cal.next_workday(cur_d, include_self=False)
            continue
        ws = int(round(segs[0][0]))
        we = int(round(segs[-1][1]))
        start_scan = max(ws + 15, min_search_min if day_offset == 0 else (ws + 15))
        if cur_d == now_cur.date():
            now_m = now_cur.hour * 60 + now_cur.minute
            start_scan = max(start_scan, ((now_m + 14) // 15) * 15 + 15)

        first_ok: Optional[int] = None
        for cand_m in range(start_scan, we + 1, 15):
            chk = _evaluate_on_exec_date(cur_d, cand_m, qty, entries, cal, settings, exclude_uid, now_cur)
            if chk["status"] == "green":
                return cur_d, cand_m
            if first_ok is None and chk["status"] in ("orange", "red_agree"):
                first_ok = cand_m
        if first_ok is not None:
            return cur_d, first_ok
        cur_d = cal.next_workday(cur_d, include_self=False)
    return cur_d, int(settings["work_end_min"])


def _evaluate_on_exec_date(
    exec_date: date,
    exec_due_min: int,
    qty: int,
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str,
    now_cur: datetime,
) -> Dict[str, Any]:
    """Core single-day evaluation matching `_layout_single_day` 1-to-1!"""
    segs = build_effective_segments(exec_date, cal, settings)
    e_full = full_standard_day_eff_minutes(settings)
    per_cart = eff_minutes_per_green_cartridge(settings)
    g_lim = int(settings.get("green_day_limit", 60))
    r_lim = int(settings.get("red_day_limit", 100))
    h_lim = int(settings.get("hard_day_limit", 120))

    if not segs:
        return {
            "status": "blocked",
            "reason": "Выбран выходной или праздничный день.",
            "can_submit": False,
            "needs_agree": False,
            "cap_green": 0,
            "cap_hard": 0,
            "day_total_after": qty,
            "place_start": 540,
            "place_end": 540,
        }

    ws = segs[0][0]
    we = segs[-1][1]
    due_m = float(exec_due_min)

    if due_m > we + 0.5:
        return {
            "status": "blocked",
            "reason": f"Выбранное время позже конца рабочего дня ({fmt_hhmm(we)}).",
            "can_submit": False,
            "needs_agree": False,
            "cap_green": 0,
            "cap_hard": 0,
            "day_total_after": qty,
            "place_start": int(ws),
            "place_end": int(we),
        }

    if exec_date < now_cur.date():
        return {
            "status": "blocked",
            "reason": "Выбранная дата уже в прошлом.",
            "can_submit": False,
            "needs_agree": False,
            "cap_green": 0,
            "cap_hard": 0,
            "day_total_after": qty,
            "place_start": int(ws),
            "place_end": int(due_m),
        }

    now_m = float(now_cur.hour * 60 + now_cur.minute)
    if exec_date == now_cur.date() and due_m <= now_m + 1.0:
        return {
            "status": "blocked",
            "reason": f"Время {fmt_hhmm(due_m)} уже прошло (сейчас {fmt_hhmm(now_m)}).",
            "can_submit": False,
            "needs_agree": False,
            "cap_green": 0,
            "cap_hard": 0,
            "day_total_after": qty,
            "place_start": int(now_m),
            "place_end": int(due_m),
        }

    # Build current day's fixed agreed blocks (excluding the entry being edited)
    day_entries = [
        e for e in entries
        if parse_iso_date(str(e.get("work_date") or "")) == exec_date
        and not (exclude_uid and str(e.get("entry_uid") or "") == exclude_uid)
    ]
    existing_day_qty = sum(max(1, int(e.get("qty") or 1)) for e in day_entries)
    new_day_total = existing_day_qty + qty

    if new_day_total > h_lim:
        left_day = max(0, h_lim - existing_day_qty)
        return {
            "status": "blocked",
            "reason": f"Превышен потолок дня ({h_lim} шт.): уже записано {existing_day_qty} шт., можно добавить не более {left_day} шт.",
            "can_submit": False,
            "needs_agree": False,
            "cap_green": max(0, g_lim - existing_day_qty),
            "cap_hard": left_day,
            "day_total_after": new_day_total,
            "place_start": int(ws),
            "place_end": int(due_m),
        }

    blocks = _layout_single_day(exec_date, day_entries, cal, settings)
    time_floor = max(ws, now_m) if exec_date == now_cur.date() else ws

    # Check if due_m cuts strictly inside an already-agreed order's interval (immovable!)
    for b in blocks:
        if float(b["start_min"]) + 0.5 < due_m < float(b["end_min"]) - 0.5:
            return {
                "status": "busy",
                "reason": f"К {fmt_hhmm(due_m)} уже взят заказ «{b['client']}» (до {fmt_hhmm(b['end_min'])}). Пересмотрите время.",
                "can_submit": False,
                "needs_agree": False,
                "cap_green": 0,
                "cap_hard": 0,
                "day_total_after": new_day_total,
                "place_start": int(b["start_min"]),
                "place_end": int(b["end_min"]),
            }

    # Find contiguous free gap immediately ending at due_m
    prev_blk: Optional[Dict[str, Any]] = None
    for b in blocks:
        if float(b["end_min"]) <= due_m + 0.5:
            prev_blk = b

    gap_start = max(time_floor, float(prev_blk["end_min"]) if prev_blk is not None else ws)
    eff_free = effective_minutes_between(exec_date, gap_start, due_m, cal, settings)
    cap_green = interval_green_cartridges(exec_date, gap_start, due_m, cal, settings)
    cap_hard = interval_hard_cartridges(exec_date, gap_start, due_m, cal, settings)

    # Check if there's an existing same-deadline cluster right below due_m (e.g. adding more orders to 18:00)
    same_due_blocks = [b for b in blocks if abs(float(b["due_min"]) - due_m) <= 1.0 and float(b["end_min"]) <= due_m + 0.5]
    same_due_qty = sum(int(b["qty_total"]) for b in same_due_blocks)
    same_due_start = min(float(b["start_min"]) for b in same_due_blocks) if same_due_blocks else gap_start
    if exec_date == now_cur.date():
        same_due_start = max(same_due_start, time_floor)

    # Subcase A: Free gap >= 1 cartridge exists before due_m
    if eff_free >= per_cart - 1e-6:
        win_density = (float(qty) / eff_free) * e_full
        # If single-gap density exceeds ceiling, check if merging with same-deadline cluster fits within ceiling
        if win_density > float(h_lim) + 1e-6 and same_due_blocks:
            comb_eff = effective_minutes_between(exec_date, same_due_start, due_m, cal, settings)
            comb_qty = same_due_qty + qty
            comb_cap_green = interval_green_cartridges(exec_date, same_due_start, due_m, cal, settings)
            comb_cap_hard = interval_hard_cartridges(exec_date, same_due_start, due_m, cal, settings)
            comb_density = (float(comb_qty) / max(1e-6, comb_eff)) * e_full
            if comb_density <= float(h_lim) + 1e-6:
                eff_load = max(comb_density, float(new_day_total))
                sev = _severity_for_density(eff_load, settings)
                if sev == "red":
                    return {
                        "status": "red_agree",
                        "reason": f"НАДО СОГЛАСОВАТЬ! К {fmt_hhmm(due_m)} сильный перегруз (норма окна ~{comb_cap_green} шт., станет {comb_qty} шт.; за день {new_day_total} шт.).",
                        "can_submit": True,
                        "needs_agree": True,
                        "cap_green": comb_cap_green,
                        "cap_hard": comb_cap_hard,
                        "day_total_after": new_day_total,
                        "place_start": int(round(same_due_start)),
                        "place_end": int(round(due_m)),
                    }
                return {
                    "status": "orange",
                    "reason": f"Выше нормы (плотная загрузка): к {fmt_hhmm(due_m)} станет {comb_qty} шт. (норма ~{comb_cap_green} шт., за день {new_day_total} шт.).",
                    "can_submit": True,
                    "needs_agree": False,
                    "cap_green": comb_cap_green,
                    "cap_hard": comb_cap_hard,
                    "day_total_after": new_day_total,
                    "place_start": int(round(same_due_start)),
                    "place_end": int(round(due_m)),
                }

        if win_density > float(h_lim) + 1e-6:
            return {
                "status": "blocked",
                "reason": f"Взять невозможно! В окно {fmt_hhmm(gap_start)}–{fmt_hhmm(due_m)} максимум {cap_hard} шт. (норма ~{cap_green} шт., предел {h_lim}/день).",
                "can_submit": False,
                "needs_agree": False,
                "cap_green": cap_green,
                "cap_hard": cap_hard,
                "day_total_after": new_day_total,
                "place_start": int(round(gap_start)),
                "place_end": int(round(due_m)),
            }

        eff_load = max(win_density, float(new_day_total))
        sev = _severity_for_density(eff_load, settings)
        need_eff = float(qty) * per_cart
        p_end = min(due_m, advance_effective_minutes(exec_date, gap_start, need_eff, cal, settings)) if need_eff <= eff_free else due_m

        if sev == "red":
            return {
                "status": "red_agree",
                "reason": f"НАДО СОГЛАСОВАТЬ! В окно {fmt_hhmm(gap_start)}–{fmt_hhmm(due_m)} норма ~{cap_green} шт., выбрано {qty} шт. (за день {new_day_total} шт.).",
                "can_submit": True,
                "needs_agree": True,
                "cap_green": cap_green,
                "cap_hard": cap_hard,
                "day_total_after": new_day_total,
                "place_start": int(round(gap_start)),
                "place_end": int(round(p_end)),
            }
        if sev == "orange":
            return {
                "status": "orange",
                "reason": f"Выше нормы (плотная загрузка): в окно {fmt_hhmm(gap_start)}–{fmt_hhmm(due_m)} норма ~{cap_green} шт., за день будет {new_day_total} шт.",
                "can_submit": True,
                "needs_agree": False,
                "cap_green": cap_green,
                "cap_hard": cap_hard,
                "day_total_after": new_day_total,
                "place_start": int(round(gap_start)),
                "place_end": int(round(p_end)),
            }
        return {
            "status": "green",
            "reason": f"Время свободно (норма): {fmt_hhmm(gap_start)} – {fmt_hhmm(p_end)} (готово к {fmt_hhmm(due_m)}).",
            "can_submit": True,
            "needs_agree": False,
            "cap_green": cap_green,
            "cap_hard": cap_hard,
            "day_total_after": new_day_total,
            "place_start": int(round(gap_start)),
            "place_end": int(round(p_end)),
        }

    # Subcase B: No free gap before due_m (previous order already ends at due_m)
    if same_due_blocks:
        comb_eff = effective_minutes_between(exec_date, same_due_start, due_m, cal, settings)
        comb_qty = same_due_qty + qty
        comb_cap_green = interval_green_cartridges(exec_date, same_due_start, due_m, cal, settings)
        comb_cap_hard = interval_hard_cartridges(exec_date, same_due_start, due_m, cal, settings)
        comb_density = (float(comb_qty) / max(1e-6, comb_eff)) * e_full
        if comb_density > float(h_lim) + 1e-6:
            return {
                "status": "blocked",
                "reason": f"К {fmt_hhmm(due_m)} уже взято {same_due_qty} шт. (предел окна {comb_cap_hard} шт.) — добавить {qty} шт. невозможно!",
                "can_submit": False,
                "needs_agree": False,
                "cap_green": comb_cap_green,
                "cap_hard": comb_cap_hard,
                "day_total_after": new_day_total,
                "place_start": int(round(same_due_start)),
                "place_end": int(round(due_m)),
            }
        eff_load = max(comb_density, float(new_day_total))
        sev = _severity_for_density(eff_load, settings)
        if sev == "red":
            return {
                "status": "red_agree",
                "reason": f"НАДО СОГЛАСОВАТЬ! К {fmt_hhmm(due_m)} уже взято {same_due_qty} шт., станет {comb_qty} шт. (норма ~{comb_cap_green} шт., за день {new_day_total} шт.).",
                "can_submit": True,
                "needs_agree": True,
                "cap_green": comb_cap_green,
                "cap_hard": comb_cap_hard,
                "day_total_after": new_day_total,
                "place_start": int(round(same_due_start)),
                "place_end": int(round(due_m)),
            }
        return {
            "status": "orange",
            "reason": f"Выше нормы: к {fmt_hhmm(due_m)} уже взято {same_due_qty} шт., станет {comb_qty} шт. (норма ~{comb_cap_green} шт.).",
            "can_submit": True,
            "needs_agree": False,
            "cap_green": comb_cap_green,
            "cap_hard": comb_cap_hard,
            "day_total_after": new_day_total,
            "place_start": int(round(same_due_start)),
            "place_end": int(round(due_m)),
        }

    # Another order with a different deadline already occupies up to due_m
    return {
        "status": "busy",
        "reason": f"К {fmt_hhmm(due_m)} свободного окна нет — время уже занято согласованным заказом. Пересмотрите время.",
        "can_submit": False,
        "needs_agree": False,
        "cap_green": 0,
        "cap_hard": 0,
        "day_total_after": new_day_total,
        "place_start": int(round(gap_start)),
        "place_end": int(round(due_m)),
    }


def check_slot_availability(
    req_date: date,
    req_min: int,
    qty: int,
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Full slot evaluator for the Add/Edit dialog:
      - Applies 09:00 AM -> previous workday 18:00 rule automatically
      - Enforces immovable agreed orders & 60 (green) / 80 (orange) / 100 (red + agree) / 120 (hard block)
      - Computes earliest better free slot suggestion whenever status is busy, blocked, or red_agree
    """
    now_cur = now_dt or datetime.now()
    exec_date, exec_due_min, rolled_prev = resolve_execution_target(req_date, req_min, cal, settings)
    res = _evaluate_on_exec_date(exec_date, exec_due_min, qty, entries, cal, settings, exclude_uid, now_cur)
    res["exec_date"] = exec_date
    res["exec_due_min"] = exec_due_min
    res["rolled_to_prev_day"] = rolled_prev
    res["is_busy"] = res["status"] in ("busy", "blocked")

    if res["status"] in ("busy", "blocked", "red_agree"):
        start_search_d = exec_date if res["status"] != "blocked" or cal.is_workday(exec_date) else cal.next_workday(exec_date, include_self=False)
        sug_d, sug_m = _find_earliest_free_deadline(
            start_search_d, qty, entries, cal, settings, exclude_uid=exclude_uid, now_dt=now_cur,
            min_search_min=(exec_due_min + 15 if res["status"] == "busy" else int(settings["work_start_min"]) + 15),
        )
        res["suggested_date"] = sug_d
        res["suggested_min"] = sug_m
    else:
        res["suggested_date"] = exec_date
        res["suggested_min"] = exec_due_min

    return res


def get_day_hour_statuses(
    picked_date: date,
    qty: int,
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
    now_dt: Optional[datetime] = None,
) -> Dict[int, str]:
    """
    Returns {hour: status} for each selectable hour (09..18) on `picked_date` so the Hours dropdown
    clearly labels busy / tight / overloaded hours!
    """
    now_cur = now_dt or datetime.now()
    ws_h = int(settings["work_start_min"]) // 60
    we_h = int(settings["work_end_min"]) // 60
    out: Dict[int, str] = {}
    for h in range(ws_h, we_h + 1):
        if h == ws_h:
            chk = check_slot_availability(picked_date, h * 60, qty, entries, cal, settings, exclude_uid, now_cur)
            out[h] = "prev_day_" + chk["status"]
        else:
            chk = _evaluate_on_exec_date(picked_date, h * 60, qty, entries, cal, settings, exclude_uid, now_cur)
            out[h] = chk["status"]
    return out


def compute_today_load_summary(
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> Tuple[int, str]:
    """Returns (load_pct_of_green_norm, status_color_key: 'green'|'orange'|'red') for the header indicator."""
    now_cur = now_dt or datetime.now()
    target_d = cal.next_workday(now_cur.date(), include_self=True)
    day_qty = sum(
        max(1, int(e.get("qty") or 1))
        for e in entries
        if parse_iso_date(str(e.get("work_date") or "")) == target_d
    )
    g_lim = max(1, int(settings.get("green_day_limit", 60)))
    r_lim = max(g_lim + 1, int(settings.get("red_day_limit", 100)))
    pct = min(200, int(round((float(day_qty) / float(g_lim)) * 100.0)))
    if day_qty >= r_lim:
        return pct, "red"
    if day_qty > g_lim:
        return pct, "orange"
    return pct, "green"
