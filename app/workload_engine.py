import sqlite3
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
    "masters_count": 2,              # 2 masters by default
    "norm_min_per_cart": 12.0,       # 12 min per cartridge for 1 master (6 min effective for 2 masters)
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
        # Offline fallback: weekends + standard Russian federal holidays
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


# ==================== LOCAL SQLITE STORAGE (cache.db -> workload_entries) ====================
class WorkloadStore:
    """Self-contained SQLite repository inside existing cache.db (Stage 2 LAN/Google sync ready)."""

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
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_workload_date ON workload_entries(work_date, start_min);
                """
            )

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
            "SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at "
            f"FROM workload_entries WHERE {' AND '.join(clauses)} "
            "ORDER BY work_date ASC, start_min ASC, created_at ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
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
        rec = {
            "entry_uid": uid,
            "work_date": work_date.isoformat(),
            "start_min": int(start_min),
            "client": str(client or "").strip() or "Физ. лицо",
            "qty": max(1, int(qty or 1)),
            "comment": str(comment or "").strip(),
            "created_at": now_s,
            "updated_at": now_s,
            "deleted": 0,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workload_entries (
                    entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at, deleted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(entry_uid) DO UPDATE SET
                    work_date = excluded.work_date,
                    start_min = excluded.start_min,
                    client = excluded.client,
                    qty = excluded.qty,
                    comment = excluded.comment,
                    updated_at = excluded.updated_at,
                    deleted = 0
                """,
                (
                    rec["entry_uid"], rec["work_date"], rec["start_min"], rec["client"],
                    rec["qty"], rec["comment"], rec["created_at"], rec["updated_at"],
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
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE workload_entries SET
                    work_date = ?, start_min = ?, client = ?, qty = ?, comment = ?, updated_at = ?, deleted = 0
                WHERE entry_uid = ?
                """,
                (
                    work_date.isoformat(),
                    int(start_min),
                    str(client or "").strip() or "Физ. лицо",
                    max(1, int(qty or 1)),
                    str(comment or "").strip(),
                    now_s,
                    uid,
                ),
            )
            row = conn.execute(
                "SELECT entry_uid, work_date, start_min, client, qty, comment, created_at, updated_at "
                "FROM workload_entries WHERE entry_uid = ?",
                (uid,),
            ).fetchone()
        return dict(row) if row is not None else None

    def delete_entry(self, entry_uid: str) -> None:
        uid = str(entry_uid or "").strip()
        if not uid:
            return
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                "UPDATE workload_entries SET deleted = 1, updated_at = ? WHERE entry_uid = ?",
                (now_s, uid),
            )


# ==================== PURE MATHEMATICAL WORKLOAD ENGINE ====================
def build_day_power_segments(
    d: date,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> List[Tuple[float, float, float]]:
    """
    Splits a working day into piecewise-constant capacity segments:
      [(start_min, end_min, power_master_min_per_real_min), ...]
    During lunch intervals (default 12:00-13:00 and 14:00-15:00), speed is multiplied by lunch_speed_factor (0.75 = -25%).
    Non-working days / holidays return [].
    """
    if not cal.is_workday(d):
        return []
    ws = float(settings["work_start_min"])
    we = float(settings["work_end_min"])
    if cal.is_short_day(d):
        we = max(ws + 60.0, we - float(settings.get("preholiday_cut_min", 60)))

    base_power = float(settings["masters_count"])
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
        pwr = base_power * lunch_factor if in_lunch else base_power
        segs.append((a, b, pwr))
    return segs


def day_capacity_master_minutes(d: date, cal: ProductionCalendarCache, settings: Dict[str, Any]) -> float:
    return sum((b - a) * pwr for a, b, pwr in build_day_power_segments(d, cal, settings))


def interval_capacity_cartridges(
    d: date,
    t1: float,
    t2: float,
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
) -> int:
    """Calculates how many cartridges fit cleanly between [t1, t2] on date d (accounting for -25% lunch speed)."""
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


def compute_schedule(
    entries: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    exclude_uid: str = "",
) -> Tuple[Dict[date, List[Dict[str, Any]]], Dict[str, Tuple[date, float, date, float, bool]]]:
    """
    Places all entries sequentially onto working days, respecting each entry's requested (work_date, start_min)
    and automatically pushing overlapping batches forward and overflowing remainder across working days!

    Returns:
      - segments_by_date: {date: [segment_dict, ...]}
      - entry_spans: {entry_uid: (actual_start_date, actual_start_min, end_date, end_min, overflowed_next_day)}
    """
    norm = max(1.0, float(settings["norm_min_per_cart"]))
    ws_default = float(settings["work_start_min"])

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
        filtered.append((wd, sm, str(e.get("created_at") or ""), e))

    filtered.sort(key=lambda item: (item[0], item[1], item[2]))

    segments_by_date: Dict[date, List[Dict[str, Any]]] = {}
    entry_spans: Dict[str, Tuple[date, float, date, float, bool]] = {}

    cursor_date: Optional[date] = None
    cursor_min: float = ws_default

    for req_date, req_min, _cr, entry in filtered:
        uid = str(entry.get("entry_uid") or "")
        qty = max(1, int(entry.get("qty") or 1))
        rem_work = float(qty) * norm

        # Start at max(requested slot, previous order's end cursor)
        if cursor_date is None or req_date > cursor_date:
            cur_d = req_date
            cur_m = req_min
        elif req_date == cursor_date:
            cur_d = req_date
            cur_m = max(req_min, cursor_min)
        else:
            cur_d = cursor_date
            cur_m = cursor_min

        # Advance past day's end if needed
        segs_cur = build_day_power_segments(cur_d, cal, settings)
        while not segs_cur or cur_m >= segs_cur[-1][1] - 1e-6:
            cur_d = cal.next_workday(cur_d, include_self=False)
            segs_cur = build_day_power_segments(cur_d, cal, settings)
            cur_m = segs_cur[0][0] if segs_cur else ws_default

        actual_start_d = cur_d
        actual_start_m = cur_m
        part_index = 0
        placed_segs: List[Tuple[date, Dict[str, Any]]] = []

        while rem_work > 1e-6:
            day_segs = build_day_power_segments(cur_d, cal, settings)
            if not day_segs:
                cur_d = cal.next_workday(cur_d, include_self=False)
                cur_m = ws_default
                continue

            day_start_seg = cur_m
            day_work_done = 0.0
            day_end_seg = cur_m

            for a, b, pwr in day_segs:
                if b <= cur_m + 1e-6:
                    continue
                seg_a = max(a, cur_m)
                avail_mm = (b - seg_a) * pwr
                if rem_work <= avail_mm + 1e-6:
                    dur_real = rem_work / pwr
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
                    "start_min": day_start_seg,
                    "end_min": day_end_seg,
                    "req_date": req_date,
                    "req_min": req_min,
                    "part_index": part_index,
                    "is_continued_next": rem_work > 1e-6,
                    "is_continuation": part_index > 0,
                    "severity": "normal",
                }
                segments_by_date.setdefault(cur_d, []).append(seg_obj)
                placed_segs.append((cur_d, seg_obj))
                part_index += 1

            if rem_work > 1e-6:
                cur_d = cal.next_workday(cur_d, include_self=False)
                next_segs = build_day_power_segments(cur_d, cal, settings)
                cur_m = next_segs[0][0] if next_segs else ws_default

        end_d = placed_segs[-1][0] if placed_segs else actual_start_d
        end_m = placed_segs[-1][1]["end_min"] if placed_segs else actual_start_m
        overflowed = end_d > actual_start_d
        entry_spans[uid] = (actual_start_d, actual_start_m, end_d, end_m, overflowed)

        cursor_date = end_d
        cursor_min = end_m

    # Assign calm, clear visual load colors (green / orange / red) per day & overflow status
    for d_key, day_list in segments_by_date.items():
        cap_mm = max(1.0, day_capacity_master_minutes(d_key, cal, settings))
        day_total_mm = sum(float(s["work_mm"]) for s in day_list)
        day_ratio = day_total_mm / cap_mm
        day_overflows = any(bool(s.get("is_continued_next")) for s in day_list)

        cum_mm = 0.0
        for s in day_list:
            cum_mm += float(s["work_mm"])
            cum_ratio = cum_mm / cap_mm
            if day_overflows and (s.get("is_continued_next") or cum_ratio > 0.92):
                s["severity"] = "red"
            elif day_ratio > 0.98 and cum_ratio > 0.90:
                s["severity"] = "red"
            elif cum_ratio > 0.72 or float(s["work_mm"]) >= cap_mm * 0.30:
                s["severity"] = "orange"
            else:
                s["severity"] = "green"

    return segments_by_date, entry_spans


def compute_day_free_gaps(
    d: date,
    day_segments: List[Dict[str, Any]],
    cal: ProductionCalendarCache,
    settings: Dict[str, Any],
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    Returns clean free white intervals on date `d` with approximate cartridge capacity for hover tooltips.
    On today, free time starts no earlier than current time (`now_dt`).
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
    Evaluates whether placing `qty` cartridges at (req_date, req_min) fits immediately or conflicts
    with existing orders / non-working day / past time.
    Returns dict with:
      - is_busy: bool
      - reason: str
      - suggested_date: date
      - suggested_min: int
      - est_end_date: date
      - est_end_min: int
      - overflows_day: bool
    """
    now_cur = now_dt or datetime.now()
    ws = int(settings["work_start_min"])
    req_m = max(ws, int(req_min))

    segs_by_date, _spans = compute_schedule(entries, cal, settings, exclude_uid=exclude_uid)

    # Check if requested date is a weekend / holiday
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
        p_segs = build_day_power_segments(req_date, cal, settings)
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
                eff_min = max(ws, ((now_m + 4) // 5) * 5)
                if eff_min >= we:
                    eff_date = cal.next_workday(req_date, include_self=False)
                    eff_min = ws

    # Check overlap against scheduled blocks on eff_date
    day_blocks = sorted(segs_by_date.get(eff_date, []), key=lambda s: float(s["start_min"]))
    for b in day_blocks:
        bs, be = float(b["start_min"]), float(b["end_min"])
        if bs - 0.5 <= eff_min < be - 0.5:
            is_busy = True
            if not reason:
                reason = f"В {fmt_hhmm(req_m)} занято заказом «{b['client']}» (до {fmt_hhmm(be)})."
            eff_min = int(round(be))
            # Keep advancing if immediately followed by another block
            for b2 in day_blocks:
                if float(b2["start_min"]) <= eff_min + 0.5 and float(b2["end_min"]) > eff_min:
                    eff_min = int(round(float(b2["end_min"])))
            p_segs2 = build_day_power_segments(eff_date, cal, settings)
            we2 = int(p_segs2[-1][1]) if p_segs2 else int(settings["work_end_min"])
            if eff_min >= we2:
                eff_date = cal.next_workday(eff_date, include_self=False)
                eff_min = ws
            break

    # Simulate adding the tentative entry to get exact finish time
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
            reason = "Выбранное время пересекается с текущей очередью."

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
