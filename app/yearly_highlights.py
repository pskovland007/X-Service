from collections import Counter
from datetime import date as _py_date
from html import escape
import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.cache_db import is_individual_client
from app.date_utils import parse_date_tuple

MONTH_NAMES_RU = (
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)

WEEKDAY_SHORT_RU = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

_RE_DMY_FAST = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_RE_DIGITS = re.compile(r"\d+")
_RE_ML = re.compile(r"(\d+)\s*мл", re.IGNORECASE)
_RE_WRITEOFF = re.compile(r"спис|утил|брак|не\s*подлеж", re.IGNORECASE)
_RE_REFILL = re.compile(r"заправ", re.IGNORECASE)
_RE_NEW_CART = re.compile(r"\bнов(?:ый|ая|ое|ые|)\b|покупк", re.IGNORECASE)
_RE_FULL = re.compile(r"\bполн(?:ый|ая|ое|ые|)\b|восст", re.IGNORECASE)

_RE_PART_PATTERNS: Tuple[Tuple[str, Any], ...] = (
    ("Барабан", re.compile(r"бараб|фотовал|барик|opc|драм", re.IGNORECASE)),
    ("Чип", re.compile(r"\bчип|chip", re.IGNORECASE)),
    ("Ракель", re.compile(r"ракел", re.IGNORECASE)),
    ("Ролик заряда (PCR)", re.compile(r"ролик\s*заряд|вал\s*заряд|\bpcr\b", re.IGNORECASE)),
    ("Магнитный вал", re.compile(r"магн(?:ит|\.|)\s*вал|\bмагвал\b|магн\.", re.IGNORECASE)),
    ("Дозирующее лезвие", re.compile(r"дозир|доз\.?\s*лезв", re.IGNORECASE)),
    ("Втулки / шестерни / мелк.", re.compile(r"втулк|бушинг|шестер|пружин|контакт|вал\s*перенос|магнит", re.IGNORECASE)),
)

_RE_TONER_INLINE_HINTS: Tuple[Tuple[str, Any], ...] = (
    ("Hi-Black", re.compile(r"hi[\s\-]?black|\bхб\b|\bhb\b", re.IGNORECASE)),
    ("Handan", re.compile(r"handan|хандан", re.IGNORECASE)),
    ("SC (Static Control)", re.compile(r"\bsc\b|static\s*control|\bск\b", re.IGNORECASE)),
    ("Grafit", re.compile(r"grafit|графит|sam\s*graf", re.IGNORECASE)),
    ("CET", re.compile(r"\bcet\b|\bцет\b", re.IGNORECASE)),
    ("Cactus", re.compile(r"cactus|кактус", re.IGNORECASE)),
    ("Tomoe", re.compile(r"tomoe|томо", re.IGNORECASE)),
    ("IMEX", re.compile(r"\bimex\b|имекс", re.IGNORECASE)),
    ("Boost", re.compile(r"\bboost\b|буст", re.IGNORECASE)),
    ("3190", re.compile(r"заправка\s+3190\b", re.IGNORECASE)),
)

_RE_HIGH_YIELD_CART = re.compile(
    r"tk[\-\s]?(?:3\d{3}|4\d{2,3}|5\d{3}|6\d{3}|7\d{3})|exv|gpr|c[\-\s]?exv|tn[\-\s]?3\d{3}|cf287|cf289|cf259x|w1\d{3}x|5120|tl[\-\s]?5120|konica|bizhub|mp[\s\-]?\d{4}",
    re.IGNORECASE,
)
_RE_MID_YIELD_CART = re.compile(
    r"tk[\-\s]?1\d{3}|05[axх]|80[axх]|55[axх]|26[axх]|59[axх]|tl[\-\s]?420|mlt[\-\s]?d20|tn[\-\s]?2\d{3}|3052|3315|3325|3335|cf218|cf230|719|052|057",
    re.IGNORECASE,
)

_PRINTER_BRAND_PATTERNS: Tuple[Tuple[str, Any], ...] = (
    ("Kyocera", re.compile(r"kyocera|киосер|киос|ecosys|taskalfa|fs[\-\s]?\d{4}|m2\d{3}|p2\d{3}", re.IGNORECASE)),
    ("HP", re.compile(r"\bhp\b|laserjet|deskjet|officejet|neverstop|m\d{3}[a-z]{1,3}\b|p1102|p2035|p2055|1010|1018|1020|1320|2015", re.IGNORECASE)),
    ("Canon", re.compile(r"canon|кэнон|кенон|i[\-\s]?sensys|pixma|maxify|ir[\-\s]?\d{4}|mf\d{3,4}|lbp[\-\s]?\d{3,4}", re.IGNORECASE)),
    ("Pantum", re.compile(r"pantum|пантум|m65\d\d|m66\d\d|m67\d\d|m71\d\d|p22\d\d|p25\d\d|bm51\d\d|bp51\d\d", re.IGNORECASE)),
    ("Epson", re.compile(r"epson|эпсон|\bl\d{3,4}\b|workforce|xp[\-\s]?\d{3}", re.IGNORECASE)),
    ("Xerox", re.compile(r"xerox|ксерокс|phaser|workcentre|versalink|b2\d\d|3020|3025|3052|3225|3325|3335", re.IGNORECASE)),
    ("Brother", re.compile(r"brother|бразер|dcp[\-\s]?|mfc[\-\s]?|hl[\-\s]?", re.IGNORECASE)),
    ("Samsung", re.compile(r"samsung|самсунг|scx[\-\s]?|ml[\-\s]?\d{4}|sl[\-\s]?[mp]\d|xpress", re.IGNORECASE)),
    ("Ricoh", re.compile(r"ricoh|рико|aficio|\bsp\s?\d{3,4}\b|mp\s?\d{3,4}", re.IGNORECASE)),
    ("Konica Minolta", re.compile(r"konica|minolta|коник|bizhub", re.IGNORECASE)),
    ("Sharp / Toshiba / Lexmark", re.compile(r"sharp|toshiba|lexmark|oki|катум|katyum", re.IGNORECASE)),
)

_RE_CLASS_A3 = re.compile(r"taskalfa|bizhub|aficio|ir[\-\s]?2\d{3}|ir[\-\s]?c?\d{4}|a3|а3|копир|workcentre\s*5\d{3}|mp\s?2\d{3}", re.IGNORECASE)
_RE_CLASS_INK = re.compile(r"epson|pixma|deskjet|officejet|maxify|ink\s*tank|smart\s*tank|снпч|струйн|\bl\d{3,4}\b|\bg\d{4}\b|xp[\-\s]?\d{3}", re.IGNORECASE)
_RE_CLASS_MFP = re.compile(r"мфу|mfp|dcp|mfc|scx|workcentre|ecosys\s*m|mf\d{3,4}|m6\d{3}|m7\d{3}|bm\d{4}|m\d{3}[a-z]{0,3}\b|3025|3052|3225|3325|3335", re.IGNORECASE)

_PRINTER_WORK_CATEGORIES: Tuple[Tuple[str, Any], ...] = (
    ("ТО и профилактика", re.compile(r"\bто\b|профилакт|чистк|обслужив|смазк", re.IGNORECASE)),
    ("Термоузел (печка / плёнка)", re.compile(r"печк|термо|пленк|плёнк|тефлон|резин[\.\s]*вал|нагрев|фьюзер|fuser|бушинг", re.IGNORECASE)),
    ("Подача бумаги (ролики / захват)", re.compile(r"ролик|захват|подач|тормозн|площадк|замяти|сепаратор|лоток|подхват", re.IGNORECASE)),
    ("Прошивка / сброс / ПО", re.compile(r"прошив|сброс|памперс|абсорб|драйвер|настройк|сеть|wi[\-\s]?fi|\bпо\b", re.IGNORECASE)),
    ("Диагностика", re.compile(r"диагност|осмотр|тест", re.IGNORECASE)),
    ("Электроника / платы / БП", re.compile(r"плат|формат|блок\s*питан|\bбп\b|пайк|датчик|мотор|двигател|соленоид|шлейф|предохран", re.IGNORECASE)),
    ("Оптика / сканер / лазер", re.compile(r"лазер|сканер|оптик|зеркал|головк|печатающ|\bпг\b|промывк|прокачк", re.IGNORECASE)),
    ("Списано / без ремонта", re.compile(r"спис|утил|нецелесообраз|отказ|без\s*ремонт|на\s*запчаст", re.IGNORECASE)),
)


def _fast_parse_ymd(date_str: Any) -> Optional[Tuple[int, int, int]]:
    s = str(date_str or "").strip()
    if not s:
        return None
    m = _RE_DMY_FAST.match(s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1995 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            return (y, mo, d)
    return parse_date_tuple(s)


def _fmt_int(val: int) -> str:
    return f"{int(val or 0):,}".replace(",", " ")


def _fmt_millions(val: int) -> str:
    v = int(val or 0)
    if v >= 1_000_000:
        return f"{v / 1_000_000.0:.2f} млн".replace(".", ",")
    if v >= 10_000:
        return f"{v / 1_000.0:.1f} тыс.".replace(".", ",")
    return _fmt_int(v)


def _yoy_pct(cur: float, prev: float) -> Optional[float]:
    if prev <= 0:
        return None
    return round(((cur - prev) / prev) * 100.0, 1)


def _parse_counter_int(raw: Any) -> int:
    s = str(raw or "").strip()
    if not s:
        return 0
    if re.search(r"\d{2}\.\d{2}\.\d{4}", s):
        return 0
    cleaned = re.sub(r"[\s\u00a0'\"]+", "", s)
    m = re.match(r"^(\d+)(?:[.,]\d+)?$", cleaned)
    if not m:
        nums = _RE_DIGITS.findall(cleaned)
        if not nums:
            return 0
        val = int(nums[0])
    else:
        val = int(m.group(1))
    if val <= 0 or val > 15_000_000:
        return 0
    return val


def _is_inkjet_record(rec: Dict[str, Any], details: Dict[str, Any], work_low: str) -> bool:
    if details.get("type") == "inkjet":
        return True
    if "чернил" in work_low or "промывк" in work_low or "прокачк" in work_low or " мл" in work_low:
        return True
    num = str(rec.get("number") or "").strip()
    cart_low = str(rec.get("cartridge") or "").strip().lower()
    if not num and re.search(
        r"\b(?:pg|cl|pgi|cli|can|hp\s*(?:21|22|27|28|56|57|121|122|123|129|130|131|134|135|136|140|141|177|178|650|652|655|901|920|932|933|950|951)|440|441|445|446|510|511|512|513|521|525|526|450|451|470|471|745|746)\b",
        cart_low,
    ):
        return True
    return False


def _build_price_yield_map(price_items: Optional[List[Dict[str, Any]]]) -> Dict[str, int]:
    ymap: Dict[str, int] = {}
    for it in price_items or []:
        yp = int(it.get("yield_pages") or 0)
        if yp <= 0:
            continue
        cart = str(it.get("cartridge") or "").strip().lower()
        if not cart:
            continue
        ymap[cart] = yp
        for tok in re.split(r"[/,;()]+", cart):
            t = tok.strip()
            if len(t) >= 2 and t not in ymap:
                ymap[t] = yp
    return ymap


def _estimate_cartridge_yield_and_grams(
    cartridge: str,
    is_inkjet: bool,
    yield_map: Dict[str, int],
) -> Tuple[int, float]:
    """Returns (estimated_pages, estimated_toner_grams_for_laser)."""
    if is_inkjet:
        return (350, 0.0)
    c_low = (cartridge or "").strip().lower()
    if c_low in yield_map:
        yp = yield_map[c_low]
        grams = max(65.0, min(550.0, yp * 0.048))
        return (yp, grams)
    if c_low:
        for tok in re.split(r"[\s/,;()\-]+", c_low):
            if len(tok) >= 3 and tok in yield_map:
                yp = yield_map[tok]
                grams = max(65.0, min(550.0, yp * 0.048))
                return (yp, grams)
    if _RE_HIGH_YIELD_CART.search(c_low):
        return (10000, 380.0)
    if _RE_MID_YIELD_CART.search(c_low):
        return (3500, 165.0)
    return (1800, 95.0)


def _extract_toner_name(details: Dict[str, Any], work: str, known_toners: List[str]) -> str:
    det_t = str(details.get("toner") or "").strip()
    if det_t:
        for canonical, rx in _RE_TONER_INLINE_HINTS:
            if rx.search(det_t):
                return canonical
        return det_t
    if not work:
        return ""
    for canonical, rx in _RE_TONER_INLINE_HINTS:
        if rx.search(work):
            return canonical
    for kt in known_toners:
        kts = str(kt or "").strip()
        if kts and re.search(rf"(?i)\bзаправка\s+{re.escape(kts)}\b", work):
            return kts
    return ""


def _split_masters_list(master_raw: str) -> List[str]:
    s = str(master_raw or "").strip()
    if not s:
        return []
    parts = [p.strip() for p in re.split(r"[,+/;&]+|\s+и\s+", s) if p.strip()]
    uniq: List[str] = []
    seen = set()
    for p in parts:
        pl = p.lower()
        if pl not in seen:
            seen.add(pl)
            uniq.append(p)
    return uniq


def compute_cartridge_yearly_highlights(
    records: List[Dict[str, Any]],
    year: int,
    file_id: str = "",
    price_items: Optional[List[Dict[str, Any]]] = None,
    known_toners: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Computes rich annual highlights for Cartridges:
    - YoY comparison vs (year - 1)
    - Toner kg, total ink ml, estimated print volume (pages), eco-effect
    - B2B vs B2C balance + genuinely new organizations in `year`
    - Detailed parts/replacements & writeoff/new/full counters
    - Toner & ink rating
    - Unique numbered cartridges & Top-5 veteran cartridges by visits
    - Calendar records (peak day, peak/quiet month) & weekday load distribution (Пн–Вс)
    """
    target_y = int(year)
    prev_y = target_y - 1
    fid = (file_id or "").strip()
    yield_map = _build_price_yield_map(price_items)
    toners_cfg = list(known_toners or [])

    earliest_org_year: Dict[str, int] = {}
    has_older_history = False

    cur_total = 0
    cur_refills = 0
    cur_repairs = 0
    cur_days: Set[Tuple[int, int, int]] = set()
    cur_orgs: Set[str] = set()

    prev_total = 0
    prev_repairs = 0
    prev_days: Set[Tuple[int, int, int]] = set()
    prev_orgs: Set[str] = set()

    b2b_count = 0
    b2c_count = 0
    writeoff_count = 0
    new_cart_count = 0
    full_count = 0
    eco_saved_count = 0
    laser_refill_count = 0
    ink_refill_count = 0
    ink_orig_count = 0
    ink_compat_count = 0
    ink_total_ml = 0
    est_toner_grams = 0.0
    est_total_pages = 0

    parts_counter: Counter = Counter()
    toner_counter: Counter = Counter()
    num_visits: Counter = Counter()
    num_meta: Dict[str, Tuple[str, str]] = {}
    day_counts: Counter = Counter()
    month_counts: Counter = Counter()
    weekday_counts = [0] * 7

    for r in records or []:
        if fid and str(r.get("file_id") or "") != fid:
            continue
        ymd = _fast_parse_ymd(r.get("date_str"))
        if not ymd:
            continue
        ry, rmo, rd = ymd
        if ry < target_y:
            has_older_history = True

        org_raw = str(r.get("org") or "").strip()
        is_fl = is_individual_client(org_raw) or not org_raw
        org_low = "" if is_fl else org_raw.lower()
        if org_low:
            prev_min = earliest_org_year.get(org_low)
            if prev_min is None or ry < prev_min:
                earliest_org_year[org_low] = ry

        if ry not in (target_y, prev_y):
            continue

        work = str(r.get("work") or "").strip()
        work_low = work.lower()
        is_wo = bool(_RE_WRITEOFF.search(work_low))

        details: Dict[str, Any] = {}
        raw_det = r.get("details_json")
        if raw_det:
            try:
                parsed_d = json.loads(raw_det)
                if isinstance(parsed_d, dict):
                    details = parsed_d
            except Exception:
                details = {}

        if not is_wo:
            flags_low = {str(x).strip().lower() for x in (details.get("flags") or [])}
            if "списать" in flags_low:
                is_wo = True

        is_refill = bool(details.get("refill")) or bool(_RE_REFILL.search(work_low))
        matched_parts: List[str] = []
        if not is_wo:
            for label, rx in _RE_PART_PATTERNS:
                if rx.search(work_low):
                    matched_parts.append(label)
            if not matched_parts and details.get("parts"):
                for dp in details.get("parts") or []:
                    dps = str(dp or "").strip()
                    if not dps:
                        continue
                    hit = False
                    for label, rx in _RE_PART_PATTERNS:
                        if rx.search(dps):
                            if label not in matched_parts:
                                matched_parts.append(label)
                            hit = True
                            break
                    if not hit and dps not in matched_parts:
                        matched_parts.append(dps)
            if details.get("chip") and "Чип" not in matched_parts:
                matched_parts.append("Чип")

        is_repair = (not is_wo) and bool(matched_parts or _RE_FULL.search(work_low))

        if ry == prev_y:
            if not is_wo:
                prev_total += 1
                if is_repair:
                    prev_repairs += 1
                prev_days.add(ymd)
                if org_low:
                    prev_orgs.add(org_low)
            continue

        if is_wo:
            writeoff_count += 1
            continue

        cur_total += 1
        cur_days.add(ymd)
        if org_low:
            cur_orgs.add(org_low)
            b2b_count += 1
        else:
            b2c_count += 1

        if is_refill:
            cur_refills += 1
        if is_repair:
            cur_repairs += 1
        if _RE_NEW_CART.search(work_low):
            new_cart_count += 1
        else:
            eco_saved_count += 1
        if _RE_FULL.search(work_low):
            full_count += 1

        for mp in matched_parts:
            parts_counter[mp] += 1

        cart = str(r.get("cartridge") or "").strip()
        is_ink = _is_inkjet_record(r, details, work_low)
        if is_refill:
            pages_est, grams_est = _estimate_cartridge_yield_and_grams(cart, is_ink, yield_map)
            est_total_pages += pages_est
            if is_ink:
                ink_refill_count += 1
                ink_type = str(details.get("ink_type") or "").strip().lower()
                if ink_type == "оригинал" or "оригинал" in work_low:
                    ink_orig_count += 1
                else:
                    ink_compat_count += 1
                ml_val = int(details.get("ink_ml") or 0)
                if ml_val <= 0:
                    m_ml = _RE_ML.search(work)
                    if m_ml:
                        ml_val = int(m_ml.group(1))
                ink_total_ml += ml_val if ml_val > 0 else 10
            else:
                laser_refill_count += 1
                est_toner_grams += grams_est
                t_name = _extract_toner_name(details, work, toners_cfg)
                if t_name:
                    toner_counter[t_name] += 1

        num = str(r.get("number") or "").strip()
        if num and num != "0":
            num_visits[num] += 1
            if num not in num_meta or (org_raw and not num_meta[num][1]):
                num_meta[num] = (cart or "—", "Физ. лицо" if is_fl else org_raw)

        day_counts[ymd] += 1
        month_counts[rmo] += 1
        try:
            wd = _py_date(ry, rmo, rd).weekday()
            weekday_counts[wd] += 1
        except ValueError:
            pass

    new_orgs_count: Optional[int] = None
    if has_older_history:
        new_orgs_count = sum(1 for ol in cur_orgs if earliest_org_year.get(ol) == target_y)

    cur_avg = round(cur_total / len(cur_days), 1) if cur_days else 0.0
    prev_avg = round(prev_total / len(prev_days), 1) if prev_days else 0.0

    yoy = {
        "prev_year": prev_y,
        "has_prev": prev_total > 0,
        "prev_total": prev_total,
        "total_pct": _yoy_pct(cur_total, prev_total),
        "repairs_pct": _yoy_pct(cur_repairs, prev_repairs),
        "avg_pct": _yoy_pct(cur_avg, prev_avg),
        "clients_pct": _yoy_pct(len(cur_orgs), len(prev_orgs)),
    }

    veterans = []
    for num, cnt in num_visits.most_common(5):
        if cnt < 2:
            continue
        c_model, c_org = num_meta.get(num, ("—", "—"))
        veterans.append({"number": num, "cartridge": c_model, "org": c_org, "visits": int(cnt)})

    peak_day = None
    if day_counts:
        (py, pm, pd), pcnt = day_counts.most_common(1)[0]
        peak_day = {"date_str": f"{pd:02d}.{pm:02d}.{py:04d}", "count": int(pcnt)}

    active_months = [(m, c) for m, c in month_counts.items() if c > 0]
    peak_month = None
    quiet_month = None
    if active_months:
        pm_num, pm_cnt = max(active_months, key=lambda x: x[1])
        peak_month = {"name": MONTH_NAMES_RU[pm_num - 1], "count": int(pm_cnt)}
        if len(active_months) >= 2:
            qm_num, qm_cnt = min(active_months, key=lambda x: x[1])
            quiet_month = {"name": MONTH_NAMES_RU[qm_num - 1], "count": int(qm_cnt)}

    parts_rows = [{"name": k, "count": int(v)} for k, v in parts_counter.most_common(10)]
    if full_count > 0:
        parts_rows.append({"name": "Полный / восстановление", "count": int(full_count)})
    if new_cart_count > 0:
        parts_rows.append({"name": "Выдано новых картриджей", "count": int(new_cart_count)})
    if writeoff_count > 0:
        parts_rows.append({"name": "Списано (не в общем итоге)", "count": int(writeoff_count)})

    toner_rows = [{"name": k, "count": int(v)} for k, v in toner_counter.most_common(10)]
    if ink_refill_count > 0:
        ink_label = f"Чернила (совмест.: {ink_compat_count}, ориг.: {ink_orig_count})"
        toner_rows.append({"name": ink_label, "count": int(ink_refill_count)})

    b2b_pct = round((b2b_count / cur_total) * 100.0, 1) if cur_total > 0 else 0.0
    b2c_pct = round(100.0 - b2b_pct, 1) if cur_total > 0 else 0.0

    return {
        "kind": "cartridges",
        "year": target_y,
        "total_done": cur_total,
        "yoy": yoy,
        "b2b_count": b2b_count,
        "b2c_count": b2c_count,
        "b2b_pct": b2b_pct,
        "b2c_pct": b2c_pct,
        "unique_orgs": len(cur_orgs),
        "new_orgs_count": new_orgs_count,
        "toner_kg": round(est_toner_grams / 1000.0, 1),
        "ink_total_ml": int(ink_total_ml),
        "ink_refills": int(ink_refill_count),
        "ink_orig_count": int(ink_orig_count),
        "ink_compat_count": int(ink_compat_count),
        "laser_refills": int(laser_refill_count),
        "est_total_pages": int(est_total_pages),
        "eco_saved_count": int(eco_saved_count),
        "eco_plastic_kg": int(round(eco_saved_count * 0.55)),
        "writeoff_count": int(writeoff_count),
        "new_cart_count": int(new_cart_count),
        "full_count": int(full_count),
        "parts_rows": parts_rows,
        "toner_rows": toner_rows,
        "unique_numbers": len(num_visits),
        "veterans": veterans,
        "peak_day": peak_day,
        "peak_month": peak_month,
        "quiet_month": quiet_month,
        "weekday_counts": weekday_counts,
    }


def _detect_printer_brand(device: str) -> str:
    dev = (device or "").strip()
    if not dev:
        return "Прочие"
    for b_name, rx in _PRINTER_BRAND_PATTERNS:
        if rx.search(dev):
            return b_name
    return "Прочие"


def _detect_printer_class(device: str, work: str) -> str:
    txt = f"{device or ''} {work or ''}"
    if _RE_CLASS_A3.search(txt):
        return "Копиры А3"
    if _RE_CLASS_INK.search(txt):
        return "Струйные / СНПЧ"
    if _RE_CLASS_MFP.search(txt):
        return "Лазерные МФУ"
    return "Лазерные принтеры"


def compute_printer_yearly_highlights(
    records: List[Dict[str, Any]],
    year: int,
) -> Dict[str, Any]:
    """
    Computes rich annual highlights for Printers (strictly WITHOUT money or part-brand metrics):
    - YoY comparison vs (year - 1)
    - Unique devices (S/n) + total accumulated mileage (pages) + average mileage + Top-5 mileage veterans
    - First-time fix rate (S/n with no repeat visit within 30 days) + Top-5 frequent guests (S/n)
    - Top brands + Device class breakdown (МФУ / Принтеры / Копиры А3 / Струйные)
    - Failure / work category structure
    - Top clients + B2B vs B2C balance + genuinely new clients in `year`
    - Team repairs (2+ masters), calendar records & weekday rhythm (Пн–Вс)
    """
    target_y = int(year)
    prev_y = target_y - 1

    earliest_client_year: Dict[str, int] = {}
    has_older_history = False

    cur_total = 0
    cur_repairs = 0
    cur_days: Set[Tuple[int, int, int]] = set()
    cur_orgs: Set[str] = set()

    prev_total = 0
    prev_repairs = 0
    prev_days: Set[Tuple[int, int, int]] = set()
    prev_orgs: Set[str] = set()

    b2b_count = 0
    b2c_count = 0
    team_repairs_count = 0

    brand_counter: Counter = Counter()
    class_counter: Counter = Counter()
    category_counter: Counter = Counter()
    client_counter: Counter = Counter()
    client_display: Dict[str, str] = {}

    day_counts: Counter = Counter()
    month_counts: Counter = Counter()
    weekday_counts = [0] * 7

    serial_visits: Dict[str, List[Tuple[_py_date, str, str]]] = {}
    mileage_by_key: Dict[str, Tuple[int, str, str, str]] = {}

    for r in records or []:
        ymd = _fast_parse_ymd(r.get("date_str"))
        if not ymd:
            continue
        ry, rmo, rd = ymd
        if ry < target_y:
            has_older_history = True

        cl_raw = str(r.get("client") or "").strip()
        is_fl = is_individual_client(cl_raw) or not cl_raw or cl_raw.lower().startswith(("а00", "a00"))
        cl_low = "" if is_fl else cl_raw.lower()
        if cl_low:
            prev_min = earliest_client_year.get(cl_low)
            if prev_min is None or ry < prev_min:
                earliest_client_year[cl_low] = ry

        if ry not in (target_y, prev_y):
            continue

        work = str(r.get("work") or "").strip()
        work_low = work.lower()
        is_only_to_or_diag = bool(
            re.search(r"\bто\b|профилакт|диагност|чистк", work_low)
            and not re.search(r"замен|ремонт|печк|термо|ролик|плат|прошив|восст|пайк|пленк|плёнк", work_low)
        )
        is_repair = bool(work_low) and not is_only_to_or_diag and not bool(_RE_WRITEOFF.search(work_low))

        if ry == prev_y:
            prev_total += 1
            if is_repair:
                prev_repairs += 1
            prev_days.add(ymd)
            if cl_low:
                prev_orgs.add(cl_low)
            continue

        cur_total += 1
        cur_days.add(ymd)
        if cl_low:
            cur_orgs.add(cl_low)
            b2b_count += 1
            client_counter[cl_low] += 1
            if cl_low not in client_display:
                client_display[cl_low] = cl_raw
        else:
            b2c_count += 1

        if is_repair:
            cur_repairs += 1

        device = str(r.get("device") or "").strip()
        serial = str(r.get("serial") or "").strip()
        serial_norm = serial.upper() if (serial and serial not in ("-", "—", "0", "б/н", "Б/Н")) else ""
        client_disp = "Физ. лицо" if is_fl else cl_raw

        brand_counter[_detect_printer_brand(device)] += 1
        class_counter[_detect_printer_class(device, work)] += 1

        matched_any_cat = False
        for cat_lbl, rx in _PRINTER_WORK_CATEGORIES:
            if rx.search(work_low):
                category_counter[cat_lbl] += 1
                matched_any_cat = True
        if not matched_any_cat and work:
            category_counter["Прочие ремонты"] += 1

        masters_list = _split_masters_list(str(r.get("master") or ""))
        if len(masters_list) >= 2:
            team_repairs_count += 1

        cnt_pages = _parse_counter_int(r.get("counter"))
        if cnt_pages > 0:
            m_key = f"sn:{serial_norm}" if serial_norm else f"row:{r.get('id') or cur_total}"
            prev_m = mileage_by_key.get(m_key)
            if prev_m is None or cnt_pages > prev_m[0]:
                mileage_by_key[m_key] = (cnt_pages, device or "—", client_disp, serial_norm or "—")

        try:
            d_obj = _py_date(ry, rmo, rd)
            weekday_counts[d_obj.weekday()] += 1
            if serial_norm:
                serial_visits.setdefault(serial_norm, []).append((d_obj, device or "—", client_disp))
        except ValueError:
            pass

        day_counts[ymd] += 1
        month_counts[rmo] += 1

    eligible_repairs = 0
    returned_within_30d = 0
    frequent_guests: List[Dict[str, Any]] = []
    for sn, vlist in serial_visits.items():
        vlist.sort(key=lambda x: x[0])
        unique_visit_dates: List[_py_date] = []
        for dt_i, _dev, _cl in vlist:
            if not unique_visit_dates or unique_visit_dates[-1] != dt_i:
                unique_visit_dates.append(dt_i)
        if len(unique_visit_dates) >= 2:
            frequent_guests.append(
                {
                    "serial": sn,
                    "device": vlist[-1][1],
                    "client": vlist[-1][2],
                    "visits": len(unique_visit_dates),
                }
            )
        for idx_d, d_cur in enumerate(unique_visit_dates):
            eligible_repairs += 1
            if idx_d + 1 < len(unique_visit_dates):
                gap_days = (unique_visit_dates[idx_d + 1] - d_cur).days
                if 1 <= gap_days <= 30:
                    returned_within_30d += 1

    frequent_guests.sort(key=lambda x: (-x["visits"], x["serial"]))
    frequent_guests = frequent_guests[:5]

    first_time_fix_pct: Optional[float] = None
    if eligible_repairs >= 3:
        first_time_fix_pct = round(((eligible_repairs - returned_within_30d) / eligible_repairs) * 100.0, 1)

    total_fleet_pages = sum(v[0] for v in mileage_by_key.values())
    avg_device_pages = int(round(total_fleet_pages / len(mileage_by_key))) if mileage_by_key else 0
    mileage_veterans = [
        {"device": v[1], "client": v[2], "serial": v[3], "pages": int(v[0])}
        for v in sorted(mileage_by_key.values(), key=lambda x: -x[0])[:5]
    ]

    new_clients_count: Optional[int] = None
    if has_older_history:
        new_clients_count = sum(1 for cl in cur_orgs if earliest_client_year.get(cl) == target_y)

    cur_avg = round(cur_total / len(cur_days), 1) if cur_days else 0.0
    prev_avg = round(prev_total / len(prev_days), 1) if prev_days else 0.0
    yoy = {
        "prev_year": prev_y,
        "has_prev": prev_total > 0,
        "prev_total": prev_total,
        "total_pct": _yoy_pct(cur_total, prev_total),
        "repairs_pct": _yoy_pct(cur_repairs, prev_repairs),
        "avg_pct": _yoy_pct(cur_avg, prev_avg),
        "clients_pct": _yoy_pct(len(cur_orgs), len(prev_orgs)),
    }

    peak_day = None
    if day_counts:
        (py, pm, pd), pcnt = day_counts.most_common(1)[0]
        peak_day = {"date_str": f"{pd:02d}.{pm:02d}.{py:04d}", "count": int(pcnt)}

    active_months = [(m, c) for m, c in month_counts.items() if c > 0]
    peak_month = None
    quiet_month = None
    if active_months:
        pm_num, pm_cnt = max(active_months, key=lambda x: x[1])
        peak_month = {"name": MONTH_NAMES_RU[pm_num - 1], "count": int(pm_cnt)}
        if len(active_months) >= 2:
            qm_num, qm_cnt = min(active_months, key=lambda x: x[1])
            quiet_month = {"name": MONTH_NAMES_RU[qm_num - 1], "count": int(qm_cnt)}

    b2b_pct = round((b2b_count / cur_total) * 100.0, 1) if cur_total > 0 else 0.0
    b2c_pct = round(100.0 - b2b_pct, 1) if cur_total > 0 else 0.0

    top_brands = [
        {"name": k, "count": int(v), "pct": round((v / cur_total) * 100.0, 1) if cur_total else 0.0}
        for k, v in brand_counter.most_common(8)
    ]
    device_classes = [
        {"name": k, "count": int(v), "pct": round((v / cur_total) * 100.0, 1) if cur_total else 0.0}
        for k, v in class_counter.most_common(6)
    ]
    work_categories = [
        {"name": k, "count": int(v), "pct": round((v / cur_total) * 100.0, 1) if cur_total else 0.0}
        for k, v in category_counter.most_common(10)
    ]
    top_clients = [
        {
            "name": client_display.get(cl_l, cl_l),
            "count": int(cnt),
            "pct": round((cnt / cur_total) * 100.0, 1) if cur_total else 0.0,
        }
        for cl_l, cnt in client_counter.most_common(10)
    ]

    return {
        "kind": "printers",
        "year": target_y,
        "total_done": cur_total,
        "yoy": yoy,
        "unique_serials": len(serial_visits),
        "mileage_devices_count": len(mileage_by_key),
        "total_fleet_pages": int(total_fleet_pages),
        "avg_device_pages": int(avg_device_pages),
        "mileage_veterans": mileage_veterans,
        "frequent_guests": frequent_guests,
        "first_time_fix_pct": first_time_fix_pct,
        "eligible_sn_repairs": int(eligible_repairs),
        "returned_30d": int(returned_within_30d),
        "team_repairs_count": int(team_repairs_count),
        "b2b_count": b2b_count,
        "b2c_count": b2c_count,
        "b2b_pct": b2b_pct,
        "b2c_pct": b2c_pct,
        "unique_orgs": len(cur_orgs),
        "new_clients_count": new_clients_count,
        "top_brands": top_brands,
        "device_classes": device_classes,
        "work_categories": work_categories,
        "top_clients": top_clients,
        "peak_day": peak_day,
        "peak_month": peak_month,
        "quiet_month": quiet_month,
        "weekday_counts": weekday_counts,
    }


def _fmt_yoy_badge_html(label: str, pct: Optional[float]) -> str:
    if pct is None:
        return ""
    sign = "+" if pct > 0 else ""
    if pct > 0:
        bg, fg, bd = "#EAFAF1", "#145A32", "#A9DFBF"
    elif pct < 0:
        bg, fg, bd = "#FDEDEC", "#922B21", "#F5B7B1"
    else:
        bg, fg, bd = "#F4F6F7", "#566573", "#D5DBDB"
    return (
        f"<span style='display:inline-block;background:{bg};color:{fg};border:1px solid {bd};"
        f"border-radius:4px;padding:2px 7px;margin-right:6px;font-size:8.5pt;font-weight:700;'>"
        f"{escape(label)}: {sign}{pct:.1f}%</span>"
    )


def build_yearly_highlights_print_html(hl: Dict[str, Any]) -> str:
    """Renders compact, clean print-ready HTML block to append to annual PDF/Print reports."""
    if not hl or int(hl.get("total_done") or 0) <= 0:
        return ""

    kind = hl.get("kind")
    yr = int(hl.get("year") or 0)
    yoy = hl.get("yoy") or {}
    yoy_badges = ""
    if yoy.get("has_prev"):
        yoy_badges = (
            f"<div style='margin:4px 0 8px 0;'>"
            f"<span style='font-size:8.5pt;color:#566573;margin-right:6px;'>К {yoy.get('prev_year')} г.:</span>"
            + _fmt_yoy_badge_html("Всего", yoy.get("total_pct"))
            + _fmt_yoy_badge_html("Ремонты", yoy.get("repairs_pct"))
            + _fmt_yoy_badge_html("Ср./день", yoy.get("avg_pct"))
            + _fmt_yoy_badge_html("Клиенты", yoy.get("clients_pct"))
            + "</div>"
        )

    wd_cells = "".join(
        f"<td style='text-align:center;border:1px solid #D5E2DA;padding:3px 6px;'><b>{WEEKDAY_SHORT_RU[i]}</b><br>{hl['weekday_counts'][i]}</td>"
        for i in range(7)
    )
    peak_d = hl.get("peak_day")
    peak_m = hl.get("peak_month")
    quiet_m = hl.get("quiet_month")
    cal_parts = []
    if peak_d:
        cal_parts.append(f"Пиковый день: <b>{escape(peak_d['date_str'])}</b> ({peak_d['count']} шт.)")
    if peak_m:
        cal_parts.append(f"Пиковый месяц: <b>{escape(peak_m['name'])}</b> ({peak_m['count']} шт.)")
    if quiet_m:
        cal_parts.append(f"Спокойный месяц: <b>{escape(quiet_m['name'])}</b> ({quiet_m['count']} шт.)")
    cal_line = " &nbsp;•&nbsp; ".join(cal_parts)

    if kind == "cartridges":
        new_c = hl.get("new_orgs_count")
        new_str = f", новых в {yr} г.: <b>{new_c}</b>" if new_c is not None else ""
        toner_txt = f"~{str(hl.get('toner_kg', 0)).replace('.', ',')} кг тонера"
        if int(hl.get("ink_total_ml") or 0) > 0:
            toner_txt += f" + {_fmt_int(hl['ink_total_ml'])} мл чернил"

        parts_trs = "".join(
            f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(x['name'])}</td>"
            f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{_fmt_int(x['count'])}</td></tr>"
            for x in (hl.get("parts_rows") or [])
        )
        toner_trs = "".join(
            f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(x['name'])}</td>"
            f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{_fmt_int(x['count'])}</td></tr>"
            for x in (hl.get("toner_rows") or [])
        )
        vet_trs = "".join(
            f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;font-weight:700;'>№ {escape(v['number'])}</td>"
            f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(v['cartridge'])}</td>"
            f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(v['org'])}</td>"
            f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{v['visits']}</td></tr>"
            for v in (hl.get("veterans") or [])
        )

        return f"""
        <div style="margin-top:16px;page-break-inside:avoid;">
          <h3 style="color:#145A32;border-bottom:2px solid #198744;padding-bottom:3px;margin:0 0 6px 0;">
            Итоги {yr} года — масштаб и детализация работ
          </h3>
          {yoy_badges}
          <table width="100%" cellspacing="0" cellpadding="6" style="border-collapse:collapse;margin-bottom:10px;font-size:9pt;">
            <tr>
              <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Материалы года</b><br>{toner_txt}</td>
              <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Объём печати</b><br>~{_fmt_millions(hl['est_total_pages'])} стр.</td>
              <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Эко-эффект</b><br>{_fmt_int(hl['eco_saved_count'])} шт. (~{_fmt_int(hl['eco_plastic_kg'])} кг пластика)</td>
              <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Юрлица / Физ. лица</b><br>{hl['b2b_pct']:.0f}% / {hl['b2c_pct']:.0f}% (орг.: {hl['unique_orgs']}{new_str})</td>
            </tr>
          </table>
          <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:10px;font-size:8.8pt;">
            <tr>
              <td width="49%" valign="top">
                <div style="font-weight:700;color:#145A32;margin-bottom:3px;">Замены деталей и статусы</div>
                <table width="100%" cellspacing="0" style="border-collapse:collapse;">
                  <tr style="background:#EAFAF1;"><th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Операция / деталь</th><th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Шт.</th></tr>
                  {parts_trs or '<tr><td colspan="2" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Нет данных</td></tr>'}
                </table>
              </td>
              <td width="2%"></td>
              <td width="49%" valign="top">
                <div style="font-weight:700;color:#145A32;margin-bottom:3px;">Рейтинг тонеров и чернил</div>
                <table width="100%" cellspacing="0" style="border-collapse:collapse;">
                  <tr style="background:#EAFAF1;"><th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Материал</th><th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Заправок</th></tr>
                  {toner_trs or '<tr><td colspan="2" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Тонеры не указывались</td></tr>'}
                </table>
              </td>
            </tr>
          </table>
          <div style="font-weight:700;color:#145A32;margin:6px 0 3px 0;font-size:9pt;">
            «Долгожители года» (уникальных № за год: {_fmt_int(hl['unique_numbers'])})
          </div>
          <table width="100%" cellspacing="0" style="border-collapse:collapse;margin-bottom:8px;font-size:8.8pt;">
            <tr style="background:#EAFAF1;">
              <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">№</th>
              <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Картридж</th>
              <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Клиент</th>
              <th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Визитов</th>
            </tr>
            {vet_trs or '<tr><td colspan="4" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Нет повторных визитов по №</td></tr>'}
          </table>
          <div style="font-size:8.6pt;color:#2C3E50;margin-bottom:4px;">{cal_line}</div>
          <table width="100%" cellspacing="0" style="border-collapse:collapse;font-size:8.5pt;">
            <tr>{wd_cells}</tr>
          </table>
        </div>
        """

    new_c = hl.get("new_clients_count")
    new_str = f", новых: <b>{new_c}</b>" if new_c is not None else ""
    ftf = hl.get("first_time_fix_pct")
    ftf_txt = f"<b>{ftf:.1f}%</b>" if ftf is not None else "—"

    brand_trs = "".join(
        f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(x['name'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{x['count']} ({x['pct']:.0f}%)</td></tr>"
        for x in (hl.get("top_brands") or [])
    )
    cat_trs = "".join(
        f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(x['name'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{x['count']} ({x['pct']:.0f}%)</td></tr>"
        for x in (hl.get("work_categories") or [])
    )
    vet_trs = "".join(
        f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(v['device'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(v['client'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(v['serial'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{_fmt_int(v['pages'])}</td></tr>"
        for v in (hl.get("mileage_veterans") or [])
    )
    guest_trs = "".join(
        f"<tr><td style='border:1px solid #D5E2DA;padding:3px 6px;font-weight:700;'>{escape(g['serial'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(g['device'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;'>{escape(g['client'])}</td>"
        f"<td style='border:1px solid #D5E2DA;padding:3px 6px;text-align:right;font-weight:700;'>{g['visits']}</td></tr>"
        for g in (hl.get("frequent_guests") or [])
    )
    cls_str = " &nbsp;•&nbsp; ".join(
        f"{escape(c['name'])}: <b>{c['count']}</b> ({c['pct']:.0f}%)" for c in (hl.get("device_classes") or [])
    )

    return f"""
    <div style="margin-top:16px;page-break-inside:avoid;">
      <h3 style="color:#145A32;border-bottom:2px solid #198744;padding-bottom:3px;margin:0 0 6px 0;">
        Итоги {yr} года — парк техники и структура работ
      </h3>
      {yoy_badges}
      <table width="100%" cellspacing="0" cellpadding="6" style="border-collapse:collapse;margin-bottom:8px;font-size:9pt;">
        <tr>
          <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Суммарный пробег парка</b><br>{_fmt_millions(hl['total_fleet_pages'])} стр. (ср. {_fmt_int(hl['avg_device_pages'])})</td>
          <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>С первого раза (30 дн.)</b><br>{ftf_txt} (по S/n)</td>
          <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Юрлица / Физ. лица</b><br>{hl['b2b_pct']:.0f}% / {hl['b2c_pct']:.0f}% (орг.: {hl['unique_orgs']}{new_str})</td>
          <td width="25%" style="border:1px solid #C8D8CE;background:#F4FAF6;"><b>Командные ремонты</b><br>{_fmt_int(hl['team_repairs_count'])} шт. (2+ мастера)</td>
        </tr>
      </table>
      <div style="font-size:8.6pt;color:#2C3E50;margin-bottom:8px;"><b>Классы техники:</b> {cls_str or '—'}</div>
      <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:10px;font-size:8.8pt;">
        <tr>
          <td width="49%" valign="top">
            <div style="font-weight:700;color:#145A32;margin-bottom:3px;">Топ брендов техники</div>
            <table width="100%" cellspacing="0" style="border-collapse:collapse;">
              <tr style="background:#EAFAF1;"><th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Бренд</th><th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Шт.</th></tr>
              {brand_trs or '<tr><td colspan="2" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Нет данных</td></tr>'}
            </table>
          </td>
          <td width="2%"></td>
          <td width="49%" valign="top">
            <div style="font-weight:700;color:#145A32;margin-bottom:3px;">Структура поломок</div>
            <table width="100%" cellspacing="0" style="border-collapse:collapse;">
              <tr style="background:#EAFAF1;"><th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Категория</th><th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Шт.</th></tr>
              {cat_trs or '<tr><td colspan="2" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Нет данных</td></tr>'}
            </table>
          </td>
        </tr>
      </table>
      <div style="font-weight:700;color:#145A32;margin:6px 0 3px 0;font-size:9pt;">«Ветераны пробега» (по счётчику)</div>
      <table width="100%" cellspacing="0" style="border-collapse:collapse;margin-bottom:8px;font-size:8.8pt;">
        <tr style="background:#EAFAF1;">
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Аппарат</th>
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Клиент</th>
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">S/n</th>
          <th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Пробег</th>
        </tr>
        {vet_trs or '<tr><td colspan="4" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Счётчики не заполнены</td></tr>'}
      </table>
      <div style="font-weight:700;color:#145A32;margin:6px 0 3px 0;font-size:9pt;">«Частые гости» (повторные визиты по S/n)</div>
      <table width="100%" cellspacing="0" style="border-collapse:collapse;margin-bottom:8px;font-size:8.8pt;">
        <tr style="background:#EAFAF1;">
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">S/n</th>
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Аппарат</th>
          <th align="left" style="border:1px solid #D5E2DA;padding:3px 6px;">Клиент</th>
          <th align="right" style="border:1px solid #D5E2DA;padding:3px 6px;">Визитов</th>
        </tr>
        {guest_trs or '<tr><td colspan="4" style="border:1px solid #D5E2DA;padding:4px;color:#7F8C8D;">Повторных визитов по S/n нет</td></tr>'}
      </table>
      <div style="font-size:8.6pt;color:#2C3E50;margin-bottom:4px;">{cal_line}</div>
      <table width="100%" cellspacing="0" style="border-collapse:collapse;font-size:8.5pt;">
        <tr>{wd_cells}</tr>
      </table>
    </div>
    """


def inject_html_before_body_end(base_html: str, extra_html: str) -> str:
    if not extra_html:
        return base_html
    low = base_html.lower()
    idx = low.rfind("</body>")
    if idx >= 0:
        return base_html[:idx] + extra_html + base_html[idx:]
    return base_html + extra_html
