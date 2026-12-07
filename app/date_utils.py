import re
from datetime import date
from typing import Iterable, Optional, Tuple


_SLASH_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")


def detect_slash_date_order(raw_dates: Iterable[str]) -> str:
    """
    Detects whether slash-separated dates in a sheet column use 'dmy' (dd/MM/yyyy)
    or 'mdy' (US Google Sheets M/d/yyyy).
    - Any date with first part > 12 (e.g. 25/11/2026) proves 'dmy'.
    - Any date with second part > 12 (e.g. 8/23/2023) proves 'mdy'.
    - Leading zeros (e.g. 04/12/2026) strongly indicate Russian/EU 'dmy'.
    """
    dmy_proof = 0
    mdy_proof = 0
    leading_zero_hits = 0
    for raw in raw_dates:
        s = str(raw or "").strip().split(" ")[0].strip()
        if "/" not in s:
            continue
        m = _SLASH_RE.match(s)
        if not m:
            continue
        g1, g2 = m.group(1), m.group(2)
        a, b = int(g1), int(g2)
        if a > 12 and b <= 12:
            dmy_proof += 1
        elif b > 12 and a <= 12:
            mdy_proof += 1
        if (len(g1) == 2 and g1.startswith("0")) or (len(g2) == 2 and g2.startswith("0")):
            leading_zero_hits += 1

    if dmy_proof > mdy_proof:
        return "dmy"
    if mdy_proof > dmy_proof:
        return "mdy"
    if leading_zero_hits > 0:
        return "dmy"
    return "dmy"


def parse_date_tuple(raw: str, slash_order: str = "auto") -> Optional[Tuple[int, int, int]]:
    """
    Parses Russian dot dates (dd.MM.yyyy), slash dates (dd/MM/yyyy or US M/d/yyyy),
    and ISO dates (yyyy-MM-dd) into (year, month, day).
    """
    s = str(raw or "").strip()
    if not s:
        return None
    # Drop optional trailing time component (e.g. "28.11.2026 14:20:00")
    s = s.split(" ")[0].strip()

    # Dot format: dd.MM.yyyy or d.M.yy
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            date(y, mo, d)
            return (y, mo, d)
        except ValueError:
            try:
                date(y, d, mo)
                return (y, d, mo)
            except ValueError:
                return None

    # Slash format: dd/MM/yyyy (Russian/EU, e.g. 04/12/2026) or US M/d/yyyy (e.g. 8/23/2023)
    m = _SLASH_RE.match(s)
    if m:
        g1, g2 = m.group(1), m.group(2)
        a, b, y = int(g1), int(g2), int(m.group(3))
        if y < 100:
            y += 2000
        if a > 12:
            d, mo = a, b
        elif b > 12:
            mo, d = a, b
        elif slash_order == "mdy":
            mo, d = a, b
        elif slash_order == "dmy":
            d, mo = a, b
        else:
            # 'auto': leading zeros (04/12/2026) and Russian default -> dd/MM/yyyy
            d, mo = a, b
        try:
            date(y, mo, d)
            return (y, mo, d)
        except ValueError:
            try:
                date(y, d, mo)
                return (y, d, mo)
            except ValueError:
                return None

    # ISO format: yyyy-MM-dd
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            date(y, mo, d)
            return (y, mo, d)
        except ValueError:
            return None

    return None


def normalize_date_str(raw: str, slash_order: str = "auto") -> str:
    """Converts any recognized date format into canonical dd.MM.yyyy."""
    s = str(raw or "").strip()
    if not s:
        return ""
    parsed = parse_date_tuple(s, slash_order=slash_order)
    if not parsed:
        return s
    y, mo, d = parsed
    return f"{d:02d}.{mo:02d}.{y:04d}"


def date_sort_key(raw: str) -> str:
    """Returns yyyy-MM-dd for chronological comparison, or raw string if unparseable."""
    parsed = parse_date_tuple(raw)
    if not parsed:
        return str(raw or "").strip()
    y, mo, d = parsed
    return f"{y:04d}-{mo:02d}-{d:04d}"
