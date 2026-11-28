import re
from datetime import date
from typing import Optional, Tuple


def parse_date_tuple(raw: str) -> Optional[Tuple[int, int, int]]:
    """
    Parses Russian dot dates (dd.MM.yyyy), Google Sheets US slash dates (M/d/yyyy),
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
            # Fallback if accidentally swapped mm.dd.yyyy
            try:
                date(y, d, mo)
                return (y, d, mo)
            except ValueError:
                return None

    # Slash format: Google Sheets exports M/d/yyyy (e.g. 8/23/2023, 10/4/2023, 12/5/2023)
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        if a > 12:
            # Definitely d/M/yyyy
            d, mo = a, b
        else:
            # Standard Google Sheets M/d/yyyy
            mo, d = a, b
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


def normalize_date_str(raw: str) -> str:
    """Converts any recognized date format into canonical dd.MM.yyyy."""
    s = str(raw or "").strip()
    if not s:
        return ""
    parsed = parse_date_tuple(s)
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
    return f"{y:04d}-{mo:02d}-{d:02d}"
