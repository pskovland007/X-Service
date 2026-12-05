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
    "masters_count": 2,              # 2 independent nameless master streams
    "norm_min_per_cart": 12.0,       # 12 min per cartridge for 1 master (1 client = 1 master)
    "lunch_1_start": 12 * 60,        # 12:00
    "lunch_1_end": 13 * 60,          # 13:00
    "lunch_2_start": 14 * 60,        # 14:00
    "lunch_2_end": 15 * 60,          # 15:00
    "lunch_speed_factor": 0.75,      # -25% capacity during lunch windows
    "preholiday_cut_min": 60,        # -1 hour on official shortened pre-holiday workdays
}

# Built-in fallback Russian public holidays (month, day) used only when offline before first isdayoff.ru fetch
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
    res["masters_count"] = max(1, min(6, int(res["masters_count"])))
    res["norm_min_per_cart"] = max(2.0, min(90.0, float(res["norm_min_per_cart"])))
    res["lunch_speed_factor"] = max(0.25, min(1.0, float(res["lunch_speed_factor"])))
    res["preholiday_cut_min"] = max(0, min(120, int(res["preholiday_cut_min"])))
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
      '1' = non-working weekend / public holiday (0 masters)
      '2' = shortened pre-holiday workday (-1 hour)
      '4' = working weekend (treated as normal workday)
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
            "ORDER BY work_date ASC, start_min ASC, created_at ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def list_all_for_sync(self, limit: int = 500) -> List[Dict[str, Any]]:
        """Returns recent active & tombstoned entries for Google Sheet synchronization."""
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
        """Applies a single LAN or Google remote entry using Last-Write-Wins on (updated_ts, updated_at)."""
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
        """Deduplicates offline 'sync_workload' ops in pending_ops so only one push waits in queue."""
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


# ==================== PURE MATHEMATICAL 2-STREAM ENGINE + WHOLE-GLASS VISUALIZER ====================
def build_single_master_segments(
    d: date,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> List[Tuple[float, float, float]]:
    """
    Single-master piecewise speed segments on date `d`:
      [(start_min, end_min, speed_factor), ...]
    speed_factor = 1.0 normally, and lunch_speed_factor (0.75 = -25%) during 12:00-13:00 and 14:00-15:00.
    Returns [] on weekends and holidays.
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
    """Combined workshop capacity segments across all `masters_count` streams."""
    m_cnt = float(max(1, int(settings.get("masters_count", 2))))
    return [(a, b, spd * m_cnt) for a, b, spd in build_single_master_segments(d, cal, settings)]


def day_capacity_master_minutes(d: date, cal: ProductionCalendarCache, settings: Dict[str, Any]) -> float:
    return sum((b - a) * pwr for a, b, pwr in build_day_power_segments(d, cal, settings))


def interval_capacity_cartridges(
    d: date,
    t1: float,
    t2: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> int:
    """Calculates approximate cartridges fitting in free workshop glass interval [t1, t2]."""
    if t2 <= t1:
        return 0
    norm = max(1.0, float(settings["norm_min_per_cart"]))
    total_mm = 0.0
    for a, b, pwr in build_day_power_segments(d, cal, settings):
        lo = max(a, t1)
        hi = min(b, t2)
        if hi > lo:
            total_mm += (hi - lo) * pwr
    return max(0, int(round(total_mm / norm)))


def _advance_work_on_segments(
    start_min: float,
    work_mm: float,
    power_segs: List[Tuple[float, float, float]],
) -> float:
    """Consumes `work_mm` starting at `start_min` along `power_segs`, returning ending minute (clamped to day end)."""
    if not power_segs:
        return start_min
    cur = max(power_segs[0][0], float(start_min))
    rem = max(0.0, float(work_mm))
    for a, b, pwr in power_segs:
        if b <= cur + 1e-6:
            continue
        seg_a = max(a, cur)
        avail = (b - seg_a) * pwr
        if rem <= avail + 1e-6:
            return seg_a + (rem / pwr)
        rem -= avail
        cur = b
    return power_segs[-1][1]


def compute_schedule(
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
) -> Tuple[Dict[date, List[Dict[str, Any]]], Dict[str, Tuple[date, float, date, float, bool]]]:
    """
    Two-layer accurate scheduler ("1 client = 1 master" inside + "Цельный стакан" visual blocks outside):
      1) Simulates `masters_count` (default 2) independent nameless master streams:
         - Each client batch executes on ONE master stream (1.0x normal, 0.75x in lunch 12-13 & 14-15).
         - Automatically picks the stream that can start this batch earliest.
         - Produces exact real start & end times (`real_start_min`, `real_end_min`) per client,
           including multi-day overflow across weekends & holidays.
      2) Maps each day's pieces into clean full-width non-overlapping "Цельный стакан" blocks
         (`start_min`, `end_min`) whose vertical heights match exact workshop capacity share (`work_mm / M`).
    """
    norm = max(1.0, float(settings["norm_min_per_cart"]))
    ws_default = float(settings["work_start_min"])
    m_cnt = max(1, int(settings.get("masters_count", 2)))

    filtered = []
    for e in entries:
        if exclude_uid and str(e.get("entry_uid") or "") == exclude_uid:
            continue
        d = parse_iso_date(str(e.get("work_date") or ""))
        if d is None:
            continue
        wd = cal.next_workday(d, include_self=True)
        sm = max(ws_default, float(e.get("start_min") or ws_default))
        if wd != d:
            sm = ws_default
        filtered.append((wd, sm, str(e.get("created_at") or ""), str(e.get("entry_uid") or ""), e))

    filtered.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    # Independent nameless master cursors: (cursor_date, cursor_min)
    stream_cursors: List[Tuple[Optional[date], float]] = [(None, ws_default) for _ in range(m_cnt)]

    raw_by_date: Dict[date, List[Dict[str, Any]]] = {}
    entry_spans: Dict[str, Tuple[date, float, date, float, bool]] = {}

    for req_date, req_min, _cr, uid, entry in filtered:
        qty = max(1, int(entry.get("qty") or 1))
        rem_work = float(qty) * norm

        # Pick whichever nameless master stream frees up earliest for (req_date, req_min)
        best_stream = 0
        best_start: Optional[Tuple[date, float]] = None
        for s_idx in range(m_cnt):
            s_d, s_m = stream_cursors[s_idx]
            if s_d is None or req_date > s_d:
                cd, cm = req_date, req_min
            elif req_date == s_d:
                cd, cm = req_date, max(req_min, s_m)
            else:
                cd, cm = s_d, s_m

            segs_c = build_single_master_segments(cd, cal, settings)
            while not segs_c or cm >= segs_c[-1][1] - 1e-6:
                cd = cal.next_workday(cd, include_self=False)
                segs_c = build_single_master_segments(cd, cal, settings)
                cm = segs_c[0][0] if segs_c else ws_default

            if best_start is None or (cd, cm) < best_start:
                best_start = (cd, cm)
                best_stream = s_idx

        cur_d, cur_m = best_start if best_start is not None else (req_date, req_min)
        actual_start_d, actual_start_m = cur_d, cur_m
        part_index = 0
        placed_segs: List[Tuple[date, Dict[str, Any]]] = []

        # Execute batch on ONE single master stream (1.0x normal, 0.75x in lunch)
        while rem_work > 1e-6:
            day_segs = build_single_master_segments(cur_d, cal, settings)
            if not day_segs:
                cur_d = cal.next_workday(cur_d, include_self=False)
                cur_m = ws_default
                continue

            day_start_seg = cur_m
            day_work_done = 0.0
            day_end_seg = cur_m

            for a, b, spd in day_segs:
                if b <= cur_m + 1e-6:
                    continue
                seg_a = max(a, cur_m)
                avail_mm = (b - seg_a) * spd
                if rem_work <= avail_mm + 1e-6:
                    dur_real = rem_work / spd
                    day_end_seg = seg_a + dur_real
                    day_work_done += rem_work
                    cur_m = day_end_seg
                    rem_work = 0.0
                    break
                else:
                    rem_work -= avail_mm
                    day_work_done += avail_mm
                    day_end_seg = b
                    cur_m = b

            if day_end_seg > day_start_seg + 1e-6:
                seg_obj = {
                    "entry_uid": uid,
                    "client": str(entry.get("client") or "Физ. лицо"),
                    "qty_total": qty,
                    "qty_part": max(1, int(round(day_work_done / norm))),
                    "work_mm": day_work_done,
                    "comment": str(entry.get("comment") or ""),
                    "real_start_min": day_start_seg,
                    "real_end_min": day_end_seg,
                    "start_min": day_start_seg,
                    "end_min": day_end_seg,
                    "stream_idx": best_stream,
                    "req_date": req_date,
                    "req_min": req_min,
                    "part_index": part_index,
                    "is_continued_next": rem_work > 1e-6,
                    "is_continuation": part_index > 0,
                    "severity": "green",
                }
                raw_by_date.setdefault(cur_d, []).append(seg_obj)
                placed_segs.append((cur_d, seg_obj))
                part_index += 1

            if rem_work > 1e-6:
                cur_d = cal.next_workday(cur_d, include_self=False)
                next_segs = build_single_master_segments(cur_d, cal, settings)
                cur_m = next_segs[0][0] if next_segs else ws_default

        end_d = placed_segs[-1][0] if placed_segs else actual_start_d
        end_m = placed_segs[-1][1]["real_end_min"] if placed_segs else actual_start_m
        overflowed = end_d > actual_start_d
        entry_spans[uid] = (actual_start_d, actual_start_m, end_d, end_m, overflowed)
        stream_cursors[best_stream] = (end_d, end_m)

    # Layer 2: Map each day's orders into a clean, non-overlapping full-width "Цельный стакан"
    segments_by_date: Dict[date, List[Dict[str, Any]]] = {}
    for d_key, day_list in raw_by_date.items():
        day_list.sort(key=lambda s: (float(s["real_start_min"]), int(s.get("stream_idx", 0))))
        w_segs = build_day_power_segments(d_key, cal, settings)
        if not w_segs:
            continue
        day_ws = w_segs[0][0]
        day_we = w_segs[-1][1]
        cap_mm = max(1.0, sum((b - a) * pwr for a, b, pwr in w_segs))

        # Place blocks cleanly anchored at max(vis_cursor, real_start_min) with workshop-proportional glass height
        vis_cursor = day_ws
        for s in day_list:
            v_start = max(vis_cursor, float(s["real_start_min"]))
            v_end = _advance_work_on_segments(v_start, float(s["work_mm"]), w_segs)
            s["start_min"] = v_start
            s["end_min"] = v_end
            vis_cursor = v_end

        # If a late-anchored cluster slightly clipped against day_we, pack tightly downward so all blocks stay visible
        if day_list and float(day_list[-1]["end_min"]) >= day_we - 0.5:
            # Check if any block got squeezed below minimal visible height
            squeezed = any((float(s["end_min"]) - float(s["start_min"])) < 4.0 for s in day_list)
            if squeezed:
                vc = day_ws
                for s in day_list:
                    ve = _advance_work_on_segments(vc, float(s["work_mm"]), w_segs)
                    s["start_min"] = vc
                    s["end_min"] = ve
                    vc = ve

        # Assign visual load colors (green / orange / red) per day load & overflow
        day_total_mm = sum(float(s["work_mm"]) for s in day_list)
        day_ratio = day_total_mm / cap_mm
        day_overflows = any(bool(s.get("is_continued_next")) for s in day_list)
        cum_mm = 0.0
        for s in day_list:
            cum_mm += float(s["work_mm"])
            cum_ratio = cum_mm / cap_mm
            if day_overflows and (s.get("is_continued_next") or cum_ratio > 0.90):
                s["severity"] = "red"
            elif day_ratio > 0.96 and cum_ratio > 0.88:
                s["severity"] = "red"
            elif cum_ratio > 0.70 or day_ratio > 0.78:
                s["severity"] = "orange"
            else:
                s["severity"] = "green"

        segments_by_date[d_key] = day_list

    return segments_by_date, entry_spans


def compute_day_free_gaps(
    d: date,
    day_segments: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Returns clean free white intervals inside the day's "Цельный стакан" with approximate cartridge capacity.
    """
    power_segs = build_day_power_segments(d, cal, settings)
    if not power_segs:
        return []
    ws = power_segs[0][0]
    we = power_segs[-1][1]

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
        if bs > cur + 2.0:
            cap = interval_capacity_cartridges(d, cur, bs, cal, settings)
            gaps.append({"start_min": cur, "end_min": bs, "approx_qty": cap})
        cur = max(cur, be)
    if we > cur + 2.0:
        cap = interval_capacity_cartridges(d, cur, we, cal, settings)
        gaps.append({"start_min": cur, "end_min": we, "approx_qty": cap})
    return gaps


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
    Checks availability across all `masters_count` independent streams ("1 client = 1 master"):
      - If at least 1 master stream is free at (req_date, req_min) -> is_busy=False and exact 1-master finish time!
      - If ALL master streams are occupied at (req_date, req_min) -> is_busy=True and suggests earliest free window!
    """
    now_cur = now_dt or datetime.now()
    ws = int(settings["work_start_min"])
    m_cnt = max(1, int(settings.get("masters_count", 2)))
    req_m = max(ws, int(req_min))

    segs_by_date, _spans = compute_schedule(entries, cal, settings, exclude_uid=exclude_uid)

    is_busy = False
    reason = ""
    eff_date = req_date
    eff_min = req_m

    if not cal.is_workday(req_date):
        is_busy = True
        reason = "Выбран выходной или праздничный день."
        eff_date = cal.next_workday(req_date, include_self=False)
        eff_min = ws
    else:
        p_segs = build_single_master_segments(req_date, cal, settings)
        we = int(p_segs[-1][1]) if p_segs else int(settings["work_end_min"])
        if req_m >= we:
            is_busy = True
            reason = f"Время после окончания рабочего дня ({fmt_hhmm(we)})."
            eff_date = cal.next_workday(req_date, include_self=False)
            eff_min = ws
        elif req_date == now_cur.date():
            now_m = now_cur.hour * 60 + now_cur.minute
            if req_m < now_m - 5:
                is_busy = True
                reason = f"Выбранное время уже прошло (сейчас {fmt_hhmm(now_m)})."
                eff_min = max(ws, ((now_m + 14) // 15) * 15)
                if eff_min >= we:
                    eff_date = cal.next_workday(req_date, include_self=False)
                    eff_min = ws

    # Check how many independent master streams are ACTUALLY busy at (eff_date, eff_min) using real_start/real_end!
    for _guard in range(30):
        day_blocks = segs_by_date.get(eff_date, [])
        covering = [
            b for b in day_blocks
            if float(b["real_start_min"]) - 0.5 <= eff_min < float(b["real_end_min"]) - 0.5
        ]
        if len(covering) < m_cnt:
            break
        is_busy = True
        earliest_free = min(float(b["real_end_min"]) for b in covering)
        if not reason:
            reason = f"В {fmt_hhmm(req_m)} оба мастера заняты (до {fmt_hhmm(earliest_free)})."
        eff_min = int(round(earliest_free))
        p_segs_e = build_single_master_segments(eff_date, cal, settings)
        we_e = int(p_segs_e[-1][1]) if p_segs_e else int(settings["work_end_min"])
        if eff_min >= we_e:
            eff_date = cal.next_workday(eff_date, include_self=False)
            eff_min = ws

    # Simulate adding the tentative batch to get exact 1-master completion time
    probe_uid = "__probe__"
    probe_list = [e for e in entries if str(e.get("entry_uid") or "") != exclude_uid]
    probe_list.append(
        {
            "entry_uid": probe_uid,
            "work_date": eff_date.isoformat(),
            "start_min": eff_min,
            "client": "",
            "qty": max(1, int(qty or 1)),
            "comment": "",
            "created_at": "9999-12-31 23:59:59",
        }
    )
    _p_segs, p_spans = compute_schedule(probe_list, cal, settings)
    act_sd, act_sm, end_d, end_m, overflowed = p_spans.get(
        probe_uid, (eff_date, float(eff_min), eff_date, float(eff_min), False)
    )

    if act_sd != req_date or abs(act_sm - req_m) >= 2.0:
        is_busy = True
        if not reason:
            reason = "Выбранное время занято текущей очередью."

    return {
        "is_busy": is_busy,
        "reason": reason,
        "suggested_date": act_sd,
        "suggested_min": int(round(act_sm)),
        "est_end_date": end_d,
        "est_end_min": int(round(end_m)),
        "overflows_day": bool(overflowed),
    }


def compute_today_load_summary(
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> Tuple[int, str]:
    """Returns (load_pct, status_color_key: 'green'|'orange'|'red') for the header indicator dot."""
    now_cur = now_dt or datetime.now()
    target_d = cal.next_workday(now_cur.date(), include_self=True)
    segs_by_date, _spans = compute_schedule(entries, cal, settings)
    day_list = segs_by_date.get(target_d, [])
    cap_mm = max(1.0, day_capacity_master_minutes(target_d, cal, settings))
    used_mm = sum(float(s["work_mm"]) for s in day_list)
    pct = min(100, int(round((used_mm / cap_mm) * 100.0)))
    has_overflow = any(bool(s.get("is_continued_next")) for s in day_list)
    if has_overflow or pct >= 95:
        return pct, "red"
    if pct >= 70:
        return pct, "orange"
    return pct, "green"
