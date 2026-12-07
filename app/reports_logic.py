import calendar
import json
import re
from collections import Counter
from datetime import datetime
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from app.cache_db import is_individual_client
from app.date_utils import parse_date_tuple

MONTH_NAMES_RU: List[str] = [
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
]

MONTH_SHORT_RU: List[str] = [
    "Янв",
    "Фев",
    "Мар",
    "Апр",
    "Май",
    "Июн",
    "Июл",
    "Авг",
    "Сен",
    "Окт",
    "Ноя",
    "Дек",
]

_REPAIR_KEYWORDS = (
    "барабан",
    "фотобарабан",
    "ракел",
    "ролик",
    "дозирующ",
    "магнит",
    "магн.",
    "чип",
    "чистк",
    "бункер",
    "флажок",
    "промывк",
    "прокачк",
    "полный",
    "замена",
    "восстанов",
    "ремонт",
    "лезви",
    "втулк",
    "шестерн",
    "пружин",
    "контакт",
    "вал",
)

_WRITEOFF_RE = re.compile(r"(?i)(?:списа|утилиз)")
_NEW_CART_RE = re.compile(r"(?i)(?:^|[\s,;/(\-])нов(?:ый|ая|ое|ые|\.)(?=$|[\s,;/)\-])")

_PRINTER_TO_RE = re.compile(r"(?i)(?:^|[\s,+;/(\-])то(?=$|[\s,+;/)\-.])|профилактик")
_PRINTER_REPAIR_KWS = (
    "ремонт",
    "замена",
    "термопл",
    "термоуз",
    "печк",
    "ролик",
    "бушинг",
    "ракел",
    "барабан",
    "барик",
    "драм",
    "проявк",
    "абсорбер",
    "прокачк",
    "прочистк",
    "прошивк",
    "настройк",
    "блок питан",
    "кулер",
    "ламп",
    "процессор",
    "сканер",
    "коротрон",
    "восстанов",
    "переборк",
    "пайк",
    "плата",
    "матриц",
    "шестерн",
)
_PRINTER_DIAG_KWS = ("диагностик", "выезд")
_PRINTER_PC_KWS = ("системный блок", "ноутбук", "компьютер", "пк", "проектор", "монитор", "ибп", "ups")


def classify_cartridge_record(rec: Dict[str, Any]) -> Dict[str, bool]:
    """
    Classifies a single cartridge work record strictly according to X-Service rules:
    - Write-off ('Списать' / 'Списано'): excluded from all totals.
    - New cartridge ('Новый'): counts as completed AND counts towards Refills ('Заправки').
    - Refill: explicit refill OR 'Новый' cartridge.
    - Repair: replacement of parts / chip / full refurbishment / inkjet service parts.
    """
    work_raw = str(rec.get("work") or "").strip()
    work_low = work_raw.lower()

    details: Dict[str, Any] = {}
    raw_det = rec.get("details_json")
    if raw_det:
        try:
            parsed = json.loads(raw_det) if isinstance(raw_det, str) else raw_det
            if isinstance(parsed, dict):
                details = parsed
        except Exception:
            details = {}

    flags = [str(f or "").strip().lower() for f in (details.get("flags") or [])]
    parts = [str(p or "").strip() for p in (details.get("parts") or []) if str(p or "").strip()]

    is_writeoff = bool(_WRITEOFF_RE.search(work_low)) or any("списа" in f for f in flags)
    if is_writeoff:
        return {
            "is_writeoff": True,
            "is_new": False,
            "is_refill": False,
            "is_repair": False,
            "is_inkjet": False,
        }

    is_new = bool(_NEW_CART_RE.search(work_low)) or any(f.startswith("нов") for f in flags)
    is_inkjet = (
        details.get("type") == "inkjet"
        or ("чернил" in work_low)
        or ("совместим" in work_low)
        or ("оригинал" in work_low)
    )

    has_explicit_refill = bool(details.get("refill")) or ("заправк" in work_low)
    is_refill = has_explicit_refill or is_new

    has_full_flag = any("полн" in f for f in flags)
    is_repair = (
        bool(parts)
        or bool(details.get("chip"))
        or has_full_flag
        or any(kw in work_low for kw in _REPAIR_KEYWORDS)
    )

    return {
        "is_writeoff": False,
        "is_new": is_new,
        "is_refill": is_refill,
        "is_repair": is_repair,
        "is_inkjet": is_inkjet,
    }


def extract_record_ymd(rec: Dict[str, Any]) -> Optional[Tuple[int, int, int]]:
    ds = str(rec.get("date_str") or "").strip()
    if not ds:
        return None
    parsed = parse_date_tuple(ds)
    if not parsed:
        return None
    y, m, d = parsed
    if 1990 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31:
        return (y, m, d)
    return None


def available_report_years(records: List[Dict[str, Any]]) -> List[int]:
    years = set()
    for rec in records:
        ymd = extract_record_ymd(rec)
        if ymd:
            years.add(ymd[0])
    if not years:
        years.add(datetime.now().year)
    return sorted(years, reverse=True)


def compute_cartridge_report(
    records: List[Dict[str, Any]],
    mode: str = "month",
    year: int = 2026,
    month: int = 11,
    file_id: str = "",
) -> Dict[str, Any]:
    """
    Aggregates cartridge statistics for a Month or Year.
    Strictly excludes write-offs; quietly counts 'Новый' inside Refills;
    never includes billing status, typography, or COGS/profit.
    """
    is_year_mode = mode == "year"
    target_year = int(year)
    target_month = max(1, min(12, int(month)))
    fid_filter = (file_id or "").strip()

    total_done = 0
    refills_total = 0
    repairs_total = 0
    laser_count = 0
    inkjet_count = 0

    active_days = set()
    clients_counter: Counter = Counter()
    models_counter: Counter = Counter()
    masters_map: Dict[str, Dict[str, int]] = {}

    if is_year_mode:
        timeline = [
            {
                "key": m_idx,
                "label": MONTH_SHORT_RU[m_idx - 1],
                "full_label": MONTH_NAMES_RU[m_idx - 1],
                "total": 0,
                "refills": 0,
                "repairs": 0,
            }
            for m_idx in range(1, 13)
        ]
    else:
        days_in_month = calendar.monthrange(target_year, target_month)[1]
        timeline = [
            {
                "key": d_idx,
                "label": str(d_idx),
                "full_label": f"{d_idx:02d}.{target_month:02d}.{target_year}",
                "total": 0,
                "refills": 0,
                "repairs": 0,
            }
            for d_idx in range(1, days_in_month + 1)
        ]

    for rec in records:
        if fid_filter and str(rec.get("file_id") or "").strip() != fid_filter:
            continue
        ymd = extract_record_ymd(rec)
        if not ymd:
            continue
        ry, rm, rd = ymd
        if ry != target_year:
            continue
        if (not is_year_mode) and rm != target_month:
            continue

        cls = classify_cartridge_record(rec)
        if cls["is_writeoff"]:
            continue

        total_done += 1
        if cls["is_refill"]:
            refills_total += 1
        if cls["is_repair"]:
            repairs_total += 1
        if cls["is_inkjet"]:
            inkjet_count += 1
        else:
            laser_count += 1

        active_days.add((ry, rm, rd))

        master = str(rec.get("master") or "").strip() or "Не указан"
        m_ent = masters_map.get(master)
        if m_ent is None:
            m_ent = {"total": 0, "refills": 0, "repairs": 0, "days": set()}
            masters_map[master] = m_ent
        m_ent["total"] += 1
        m_ent["days"].add((ry, rm, rd))
        if cls["is_refill"]:
            m_ent["refills"] += 1
        if cls["is_repair"]:
            m_ent["repairs"] += 1

        org_raw = str(rec.get("org") or "").strip()
        if org_raw:
            org_disp = "Физ. лицо" if is_individual_client(org_raw) else org_raw
            clients_counter[org_disp] += 1

        cart = str(rec.get("cartridge") or "").strip()
        if cart:
            models_counter[cart] += 1

        bucket_idx = (rm - 1) if is_year_mode else (rd - 1)
        if 0 <= bucket_idx < len(timeline):
            b = timeline[bucket_idx]
            b["total"] += 1
            if cls["is_refill"]:
                b["refills"] += 1
            if cls["is_repair"]:
                b["repairs"] += 1

    by_master = []
    for m_name, vals in masters_map.items():
        share = round((vals["total"] / total_done) * 100.0, 1) if total_done > 0 else 0.0
        m_days = len(vals["days"])
        m_avg = round(vals["total"] / m_days, 1) if m_days > 0 else 0.0
        by_master.append(
            {
                "master": m_name,
                "total": vals["total"],
                "refills": vals["refills"],
                "repairs": vals["repairs"],
                "avg_per_day": m_avg,
                "share_pct": share,
            }
        )
    by_master.sort(key=lambda x: (-x["total"], x["master"].lower()))

    days_cnt = len(active_days)
    avg_per_day = round(total_done / days_cnt, 1) if days_cnt > 0 else 0.0
    period_title = (
        f"Годовой отчёт за {target_year} год"
        if is_year_mode
        else f"Месячный отчёт — {MONTH_NAMES_RU[target_month - 1]} {target_year}"
    )

    return {
        "section": "cartridges",
        "mode": "year" if is_year_mode else "month",
        "year": target_year,
        "month": target_month,
        "period_title": period_title,
        "total_done": total_done,
        "refills_total": refills_total,
        "repairs_total": repairs_total,
        "laser_count": laser_count,
        "inkjet_count": inkjet_count,
        "active_days": days_cnt,
        "avg_per_day": avg_per_day,
        "unique_clients": len(clients_counter),
        "by_master": by_master,
        "timeline": timeline,
        "top_clients": [{"name": k, "count": v} for k, v in clients_counter.most_common(15)],
        "top_models": [{"name": k, "count": v} for k, v in models_counter.most_common(15)],
    }


def build_report_print_html(
    report: Dict[str, Any],
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
    scope_label: str = "Все файлы",
) -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    title = escape(str(report.get("period_title") or "Отчёт"))
    total_done = int(report.get("total_done") or 0)
    refills_total = int(report.get("refills_total") or 0)
    repairs_total = int(report.get("repairs_total") or 0)
    laser_cnt = int(report.get("laser_count") or 0)
    inkjet_cnt = int(report.get("inkjet_count") or 0)
    active_days = int(report.get("active_days") or 0)
    avg_day = report.get("avg_per_day") or 0.0
    ref_pct = round((refills_total / total_done) * 100.0, 1) if total_done > 0 else 0.0

    master_rows = []
    for idx, m in enumerate(report.get("by_master") or []):
        bg = "#F8FCF9" if idx % 2 == 1 else "#FFFFFF"
        master_rows.append(
            f"<tr>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};font-weight:bold;'>{escape(m['master'])}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;font-weight:bold;color:#145A32;'>{m['total']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{m['refills']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{m['repairs']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:right;color:#566573;'>{m['share_pct']:.1f}%</td>"
            f"</tr>"
        )
    if not master_rows:
        master_rows.append("<tr><td colspan='5' style='padding:12px;text-align:center;color:#7F8C8D;'>Нет данных за выбранный период</td></tr>")

    months_section = ""
    if report.get("mode") == "year":
        m_rows = []
        for idx, b in enumerate(report.get("timeline") or []):
            bg = "#F8FCF9" if idx % 2 == 1 else "#FFFFFF"
            m_rows.append(
                f"<tr>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E2DA;background:{bg};'>{escape(b['full_label'])}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;font-weight:bold;color:#145A32;'>{b['total']}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{b['refills']}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{b['repairs']}</td>"
                f"</tr>"
            )
        months_section = f"""
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-top:12px;">
          <tr><td colspan="4" style="background:#E3F2E8;color:#145A32;font-weight:bold;font-size:10pt;padding:5px 9px;border-left:4px solid #145A32;">Разбивка по месяцам</td></tr>
          <tr>
            <th style="text-align:left;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Месяц</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Всего сделано</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Заправки</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Ремонты</th>
          </tr>
          {"".join(m_rows)}
        </table>
        """

    def _top_rows(items: List[Dict[str, Any]]) -> str:
        if not items:
            return "<tr><td colspan='2' style='padding:8px;text-align:center;color:#7F8C8D;'>Нет данных</td></tr>"
        out = []
        for idx, it in enumerate(items[:10], start=1):
            bg = "#F8FCF9" if idx % 2 == 0 else "#FFFFFF"
            out.append(
                f"<tr>"
                f"<td style='padding:4px 7px;border-bottom:1px solid #E2ECE6;background:{bg};font-size:8.5pt;'>{idx}. {escape(it['name'])}</td>"
                f"<td style='padding:4px 7px;border-bottom:1px solid #E2ECE6;background:{bg};text-align:right;font-weight:bold;color:#145A32;font-size:8.5pt;'>{it['count']}</td>"
                f"</tr>"
            )
        return "".join(out)

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 6px 10px; }}
</style>
</head>
<body>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:8px;">
    <tr>
      <td style="height:4px;background:#145A32;" width="72%"></td>
      <td style="height:4px;background:#F5B20C;" width="28%"></td>
    </tr>
  </table>
  <div style="font-size:9pt;font-weight:bold;color:#1E6F43;letter-spacing:0.8px;">{escape(org_name)} • КАРТРИДЖИ</div>
  <div style="font-size:14pt;font-weight:bold;color:#145A32;margin:2px 0;">{title}</div>
  <div style="font-size:8.5pt;color:#566573;margin-bottom:10px;">
    Журнал: <b>{escape(scope_label)}</b> &nbsp;•&nbsp; Сформирован: {today_str} &nbsp;•&nbsp; Списанные картриджи не учитываются
  </div>

  <table width="100%" cellspacing="6" cellpadding="0" style="border-collapse:separate;margin-bottom:10px;">
    <tr>
      <td width="25%" style="background:#F4FBF6;border:1px solid #B7DEC5;padding:8px 10px;">
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">ВСЕГО СДЕЛАНО</div>
        <div style="font-size:16pt;font-weight:bold;color:#145A32;">{total_done}</div>
        <div style="font-size:7.8pt;color:#566573;">Лаз.: {laser_cnt} • Стр.: {inkjet_cnt}</div>
      </td>
      <td width="25%" style="background:#F4FBF6;border:1px solid #B7DEC5;padding:8px 10px;">
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">ЗАПРАВКИ</div>
        <div style="font-size:16pt;font-weight:bold;color:#145A32;">{refills_total}</div>
        <div style="font-size:7.8pt;color:#566573;">{ref_pct:.1f}% от всех работ</div>
      </td>
      <td width="25%" style="background:#F4FBF6;border:1px solid #B7DEC5;padding:8px 10px;">
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">РЕМОНТЫ</div>
        <div style="font-size:16pt;font-weight:bold;color:#1B4F72;">{repairs_total}</div>
        <div style="font-size:7.8pt;color:#566573;">Замены узлов / чипов</div>
      </td>
      <td width="25%" style="background:#F4FBF6;border:1px solid #B7DEC5;padding:8px 10px;">
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">СРЕДНЕЕ В ДЕНЬ</div>
        <div style="font-size:16pt;font-weight:bold;color:#2C3E50;">{avg_day}</div>
        <div style="font-size:7.8pt;color:#566573;">Рабочих дней: {active_days}</div>
      </td>
    </tr>
  </table>

  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
    <tr><td colspan="5" style="background:#E3F2E8;color:#145A32;font-weight:bold;font-size:10pt;padding:5px 9px;border-left:4px solid #145A32;">Итоги по мастерам</td></tr>
    <tr>
      <th style="text-align:left;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Мастер</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Всего</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Заправки</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Ремонты</th>
      <th style="text-align:right;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Доля</th>
    </tr>
    {"".join(master_rows)}
  </table>

  {months_section}

  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-top:12px;">
    <tr>
      <td width="49%" style="vertical-align:top;">
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <tr><td colspan="2" style="background:#E3F2E8;color:#145A32;font-weight:bold;font-size:9.5pt;padding:4px 8px;border-left:4px solid #145A32;">Топ клиентов</td></tr>
          {_top_rows(report.get("top_clients") or [])}
        </table>
      </td>
      <td width="2%"></td>
      <td width="49%" style="vertical-align:top;">
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <tr><td colspan="2" style="background:#E3F2E8;color:#145A32;font-weight:bold;font-size:9.5pt;padding:4px 8px;border-left:4px solid #145A32;">Топ моделей картриджей</td></tr>
          {_top_rows(report.get("top_models") or [])}
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


# ==================== EQUIPMENT / PRINTERS REPORTS ====================
def normalize_printer_masters(raw: Any) -> List[str]:
    """
    Splits multi-master entries like 'Виктор, Андросов' into clean normalized names
    and merges case variants ('анч'/'Анч', 'даниил'/'Даниил').
    """
    s = str(raw or "").strip()
    if not s or s in ("/", "-", "—", "."):
        return ["Не указан"]
    parts = [p.strip() for p in re.split(r"[,;/+]+", s) if p.strip() and p.strip() not in ("/", "-", ".")]
    if not parts:
        return ["Не указан"]

    out: List[str] = []
    seen = set()
    for p in parts:
        low = p.lower()
        if low == "анч":
            norm = "АНЧ"
        elif low == "коста":
            norm = "Костя"
        else:
            norm = p[0].upper() + p[1:] if p else p
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            out.append(norm)
    return out or ["Не указан"]


def _normalize_device_name(raw: Any) -> str:
    s = " ".join(str(raw or "").strip().split())
    if not s:
        return ""
    # Strip legacy inline '(сч.12345)' suffixes from older rows
    s = re.sub(r"\s*\(\s*сч\.?[^)]*\)\s*", "", s, flags=re.IGNORECASE).strip()
    if not s:
        return ""
    low = s.lower()
    if low == "системный блок":
        return "Системный блок"
    if low == "ноутбук":
        return "Ноутбук"
    return s


def _extract_work_tokens(raw_work: str) -> List[str]:
    out = []
    for part in re.split(r"[,;+]+", str(raw_work or "")):
        p = " ".join(part.strip().split()).strip(".")
        if not p or len(p) < 2:
            continue
        low = p.lower()
        if low == "то":
            out.append("ТО")
        elif len(p) <= 55:
            out.append(p[0].upper() + p[1:])
    return out


def classify_printer_record(rec: Dict[str, Any]) -> Dict[str, bool]:
    work_low = str(rec.get("work") or "").strip().lower()
    dev_low = str(rec.get("device") or "").strip().lower()

    is_to = bool(_PRINTER_TO_RE.search(work_low))
    is_repair = any(kw in work_low for kw in _PRINTER_REPAIR_KWS)
    is_diag_or_visit = (not is_repair) and any(kw in work_low for kw in _PRINTER_DIAG_KWS)
    is_pc = any(kw in dev_low for kw in _PRINTER_PC_KWS)

    return {
        "is_to": is_to,
        "is_repair": is_repair,
        "is_diag_or_visit": is_diag_or_visit,
        "is_pc": is_pc,
    }


def compute_printer_report(
    records: List[Dict[str, Any]],
    mode: str = "month",
    year: int = 2026,
    month: int = 11,
) -> Dict[str, Any]:
    """
    Aggregates Equipment / Printers service statistics for a Month or Year
    (no COGS/profit, pure volume & productivity analytics).
    """
    is_year_mode = mode == "year"
    target_year = int(year)
    target_month = max(1, min(12, int(month)))

    total_done = 0
    to_total = 0
    repairs_total = 0
    printers_count = 0
    pc_other_count = 0

    active_days = set()
    unique_serials = set()
    devices_counter: Counter = Counter()
    works_counter: Counter = Counter()
    clients_counter: Counter = Counter()
    masters_map: Dict[str, Dict[str, int]] = {}
    master_credit_total = 0

    if is_year_mode:
        timeline = [
            {
                "key": m_idx,
                "label": MONTH_SHORT_RU[m_idx - 1],
                "full_label": MONTH_NAMES_RU[m_idx - 1],
                "total": 0,
                "to_count": 0,
                "repairs": 0,
            }
            for m_idx in range(1, 13)
        ]
    else:
        days_in_month = calendar.monthrange(target_year, target_month)[1]
        timeline = [
            {
                "key": d_idx,
                "label": str(d_idx),
                "full_label": f"{d_idx:02d}.{target_month:02d}.{target_year}",
                "total": 0,
                "to_count": 0,
                "repairs": 0,
            }
            for d_idx in range(1, days_in_month + 1)
        ]

    for rec in records:
        ymd = extract_record_ymd(rec)
        if not ymd:
            continue
        ry, rm, rd = ymd
        if ry != target_year:
            continue
        if (not is_year_mode) and rm != target_month:
            continue

        work_str = str(rec.get("work") or "").strip()
        dev_str = _normalize_device_name(rec.get("device"))
        if not (work_str or dev_str):
            continue

        cls = classify_printer_record(rec)
        total_done += 1
        if cls["is_to"]:
            to_total += 1
        if cls["is_repair"]:
            repairs_total += 1
        if cls["is_pc"]:
            pc_other_count += 1
        else:
            printers_count += 1

        active_days.add((ry, rm, rd))
        sn = str(rec.get("serial") or "").strip().lower()
        if sn:
            unique_serials.add(sn)

        if dev_str:
            devices_counter[dev_str] += 1

        for wt in _extract_work_tokens(work_str):
            works_counter[wt] += 1

        cl_raw = str(rec.get("client") or "").strip()
        if cl_raw:
            clients_counter["Физ. лицо" if is_individual_client(cl_raw) else cl_raw] += 1

        for m_name in normalize_printer_masters(rec.get("master")):
            m_ent = masters_map.get(m_name)
            if m_ent is None:
                m_ent = {"total": 0, "to_count": 0, "repairs": 0, "days": set()}
                masters_map[m_name] = m_ent
            m_ent["total"] += 1
            m_ent["days"].add((ry, rm, rd))
            master_credit_total += 1
            if cls["is_to"]:
                m_ent["to_count"] += 1
            if cls["is_repair"]:
                m_ent["repairs"] += 1

        bucket_idx = (rm - 1) if is_year_mode else (rd - 1)
        if 0 <= bucket_idx < len(timeline):
            b = timeline[bucket_idx]
            b["total"] += 1
            if cls["is_to"]:
                b["to_count"] += 1
            if cls["is_repair"]:
                b["repairs"] += 1

    by_master = []
    denom = master_credit_total if master_credit_total > 0 else total_done
    for m_name, vals in masters_map.items():
        share = round((vals["total"] / denom) * 100.0, 1) if denom > 0 else 0.0
        m_days = len(vals["days"])
        m_avg = round(vals["total"] / m_days, 1) if m_days > 0 else 0.0
        by_master.append(
            {
                "master": m_name,
                "total": vals["total"],
                "to_count": vals["to_count"],
                "repairs": vals["repairs"],
                "avg_per_day": m_avg,
                "share_pct": share,
            }
        )
    by_master.sort(key=lambda x: (-x["total"], x["master"].lower()))

    days_cnt = len(active_days)
    avg_per_day = round(total_done / days_cnt, 1) if days_cnt > 0 else 0.0
    period_title = (
        f"Годовой отчёт по технике за {target_year} год"
        if is_year_mode
        else f"Месячный отчёт по технике — {MONTH_NAMES_RU[target_month - 1]} {target_year}"
    )

    return {
        "section": "printers",
        "mode": "year" if is_year_mode else "month",
        "year": target_year,
        "month": target_month,
        "period_title": period_title,
        "total_done": total_done,
        "to_total": to_total,
        "repairs_total": repairs_total,
        "printers_count": printers_count,
        "pc_other_count": pc_other_count,
        "unique_serials": len(unique_serials),
        "unique_clients": len(clients_counter),
        "active_days": days_cnt,
        "avg_per_day": avg_per_day,
        "by_master": by_master,
        "timeline": timeline,
        "top_devices": [{"name": k, "count": v} for k, v in devices_counter.most_common(15)],
        "top_works": [{"name": k, "count": v} for k, v in works_counter.most_common(15)],
        "top_clients": [{"name": k, "count": v} for k, v in clients_counter.most_common(15)],
    }


def build_printer_report_print_html(
    report: Dict[str, Any],
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
) -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    title = escape(str(report.get("period_title") or "Отчёт по технике"))
    total_done = int(report.get("total_done") or 0)
    to_total = int(report.get("to_total") or 0)
    repairs_total = int(report.get("repairs_total") or 0)
    prn_cnt = int(report.get("printers_count") or 0)
    pc_cnt = int(report.get("pc_other_count") or 0)
    active_days = int(report.get("active_days") or 0)
    avg_day = report.get("avg_per_day") or 0.0
    uniq_sn = int(report.get("unique_serials") or 0)

    master_rows = []
    for idx, m in enumerate(report.get("by_master") or []):
        bg = "#F7FBFD" if idx % 2 == 1 else "#FFFFFF"
        master_rows.append(
            f"<tr>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E3EC;background:{bg};font-weight:bold;'>{escape(m['master'])}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;font-weight:bold;color:#1B4F72;'>{m['total']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;'>{m['to_count']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;'>{m['repairs']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:right;color:#566573;'>{m['share_pct']:.1f}%</td>"
            f"</tr>"
        )
    if not master_rows:
        master_rows.append("<tr><td colspan='5' style='padding:12px;text-align:center;color:#7F8C8D;'>Нет данных за выбранный период</td></tr>")

    months_section = ""
    if report.get("mode") == "year":
        m_rows = []
        for idx, b in enumerate(report.get("timeline") or []):
            bg = "#F7FBFD" if idx % 2 == 1 else "#FFFFFF"
            m_rows.append(
                f"<tr>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E3EC;background:{bg};'>{escape(b['full_label'])}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;font-weight:bold;color:#1B4F72;'>{b['total']}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;'>{b['to_count']}</td>"
                f"<td style='padding:4px 8px;border-bottom:1px solid #D5E3EC;background:{bg};text-align:center;'>{b['repairs']}</td>"
                f"</tr>"
            )
        months_section = f"""
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-top:12px;">
          <tr><td colspan="4" style="background:#E3EFF7;color:#1B4F72;font-weight:bold;font-size:10pt;padding:5px 9px;border-left:4px solid #1B4F72;">Разбивка по месяцам</td></tr>
          <tr>
            <th style="text-align:left;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Месяц</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Всего работ</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">ТО и профилактика</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Ремонты / замены</th>
          </tr>
          {"".join(m_rows)}
        </table>
        """

    def _top_rows(items: List[Dict[str, Any]]) -> str:
        if not items:
            return "<tr><td colspan='2' style='padding:8px;text-align:center;color:#7F8C8D;'>Нет данных</td></tr>"
        out = []
        for idx, it in enumerate(items[:10], start=1):
            bg = "#F7FBFD" if idx % 2 == 0 else "#FFFFFF"
            out.append(
                f"<tr>"
                f"<td style='padding:4px 7px;border-bottom:1px solid #E2ECF2;background:{bg};font-size:8.5pt;'>{idx}. {escape(it['name'])}</td>"
                f"<td style='padding:4px 7px;border-bottom:1px solid #E2ECF2;background:{bg};text-align:right;font-weight:bold;color:#1B4F72;font-size:8.5pt;'>{it['count']}</td>"
                f"</tr>"
            )
        return "".join(out)

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 6px 10px; }}
</style>
</head>
<body>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-bottom:8px;">
    <tr>
      <td style="height:4px;background:#145A32;" width="72%"></td>
      <td style="height:4px;background:#F5B20C;" width="28%"></td>
    </tr>
  </table>
  <div style="font-size:9pt;font-weight:bold;color:#1B4F72;letter-spacing:0.8px;">{escape(org_name)} • ТЕХНИКА И ПРИНТЕРЫ</div>
  <div style="font-size:14pt;font-weight:bold;color:#145A32;margin:2px 0;">{title}</div>
  <div style="font-size:8.5pt;color:#566573;margin-bottom:10px;">
    Сформирован: {today_str} &nbsp;•&nbsp; Уникальных аппаратов (S/n): <b>{uniq_sn}</b>
  </div>

  <table width="100%" cellspacing="6" cellpadding="0" style="border-collapse:separate;margin-bottom:10px;">
    <tr>
      <td width="25%" style="background:#F4F9FC;border:1px solid #B7D2E3;padding:8px 10px;">
        <div style="font-size:8pt;color:#4D6B7E;font-weight:bold;">ВСЕГО ВЫПОЛНЕНО</div>
        <div style="font-size:16pt;font-weight:bold;color:#1B4F72;">{total_done}</div>
        <div style="font-size:7.8pt;color:#566573;">Принт./МФУ: {prn_cnt} • ПК/др.: {pc_cnt}</div>
      </td>
      <td width="25%" style="background:#F4FBF6;border:1px solid #B7DEC5;padding:8px 10px;">
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">ТО И ПРОФИЛАКТИКА</div>
        <div style="font-size:16pt;font-weight:bold;color:#145A32;">{to_total}</div>
        <div style="font-size:7.8pt;color:#566573;">Обслужено с ТО</div>
      </td>
      <td width="25%" style="background:#F4F9FC;border:1px solid #B7D2E3;padding:8px 10px;">
        <div style="font-size:8pt;color:#4D6B7E;font-weight:bold;">РЕМОНТЫ / ЗАМЕНЫ</div>
        <div style="font-size:16pt;font-weight:bold;color:#1B4F72;">{repairs_total}</div>
        <div style="font-size:7.8pt;color:#566573;">Узлы, печки, ПГ, ПО</div>
      </td>
      <td width="25%" style="background:#F4F9FC;border:1px solid #B7D2E3;padding:8px 10px;">
        <div style="font-size:8pt;color:#4D6B7E;font-weight:bold;">СРЕДНЕЕ В ДЕНЬ</div>
        <div style="font-size:16pt;font-weight:bold;color:#2C3E50;">{avg_day}</div>
        <div style="font-size:7.8pt;color:#566573;">Рабочих дней: {active_days}</div>
      </td>
    </tr>
  </table>

  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
    <tr><td colspan="5" style="background:#E3EFF7;color:#1B4F72;font-weight:bold;font-size:10pt;padding:5px 9px;border-left:4px solid #1B4F72;">Итоги по мастерам</td></tr>
    <tr>
      <th style="text-align:left;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Мастер</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Всего</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">ТО</th>
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Ремонты</th>
      <th style="text-align:right;padding:5px 8px;font-size:8.5pt;color:#1B4F72;border-bottom:1.5px solid #1B4F72;">Доля</th>
    </tr>
    {"".join(master_rows)}
  </table>

  {months_section}

  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin-top:12px;">
    <tr>
      <td width="49%" style="vertical-align:top;">
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <tr><td colspan="2" style="background:#E3EFF7;color:#1B4F72;font-weight:bold;font-size:9.5pt;padding:4px 8px;border-left:4px solid #1B4F72;">Топ моделей техники</td></tr>
          {_top_rows(report.get("top_devices") or [])}
        </table>
      </td>
      <td width="2%"></td>
      <td width="49%" style="vertical-align:top;">
        <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
          <tr><td colspan="2" style="background:#E3EFF7;color:#1B4F72;font-weight:bold;font-size:9.5pt;padding:4px 8px;border-left:4px solid #1B4F72;">Топ выполненных работ</td></tr>
          {_top_rows(report.get("top_works") or [])}
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


# ==================== COMPUTERS & ELECTRONICS REPORTS + DEDUP ====================
def _dedup_signature(rec: Dict[str, Any]) -> Tuple[str, str, str]:
    ymd = extract_record_ymd(rec)
    d_key = f"{ymd[0]:04d}-{ymd[1]:02d}-{ymd[2]:02d}" if ymd else ""
    sn = str(rec.get("serial") or "").strip().lower()
    if sn and len(sn) >= 4:
        return (d_key, "sn", sn)
    cl = str(rec.get("client") or "").strip().lower()
    dev = _normalize_device_name(rec.get("device")).lower()
    return (d_key, cl, dev)


def filter_out_migrated_computer_records(
    printer_records: List[Dict[str, Any]],
    computer_records: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not computer_records:
        return list(printer_records)
    comp_sigs: Counter = Counter()
    for cr in computer_records:
        sig = _dedup_signature(cr)
        if sig[0] and (sig[2] or sig[1]):
            comp_sigs[sig] += 1
    if not comp_sigs:
        return list(printer_records)

    filtered: List[Dict[str, Any]] = []
    for pr in printer_records:
        sig = _dedup_signature(pr)
        if sig in comp_sigs and comp_sigs[sig] > 0:
            comp_sigs[sig] -= 1
            continue
        filtered.append(pr)
    return filtered


def _parse_comp_money(raw: Any) -> int:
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


def compute_computer_report(
    records: List[Dict[str, Any]],
    mode: str = "month",
    year: int = 2026,
    month: int = 11,
) -> Dict[str, Any]:
    is_year_mode = mode == "year"
    target_year = int(year)
    target_month = max(1, min(12, int(month)))

    total_done = 0
    total_gross_rub = 0
    total_ext_payout_rub = 0
    total_our_rev_rub = 0
    ext_jobs_count = 0

    active_days = set()
    unique_serials = set()
    types_counter: Counter = Counter()
    works_counter: Counter = Counter()
    clients_counter: Counter = Counter()
    masters_map: Dict[str, Dict[str, Any]] = {}
    ext_masters_map: Dict[str, Dict[str, Any]] = {}

    if is_year_mode:
        timeline = [
            {
                "key": m_idx,
                "label": MONTH_SHORT_RU[m_idx - 1],
                "full_label": MONTH_NAMES_RU[m_idx - 1],
                "total": 0,
                "gross_rub": 0,
                "payout_rub": 0,
                "our_rub": 0,
                "to_count": 0,
                "repairs": 0,
            }
            for m_idx in range(1, 13)
        ]
    else:
        days_in_month = calendar.monthrange(target_year, target_month)[1]
        timeline = [
            {
                "key": d_idx,
                "label": str(d_idx),
                "full_label": f"{d_idx:02d}.{target_month:02d}.{target_year}",
                "total": 0,
                "gross_rub": 0,
                "payout_rub": 0,
                "our_rub": 0,
                "to_count": 0,
                "repairs": 0,
            }
            for d_idx in range(1, days_in_month + 1)
        ]

    for rec in records:
        ymd = extract_record_ymd(rec)
        if not ymd:
            continue
        ry, rm, rd = ymd
        if ry != target_year:
            continue
        if (not is_year_mode) and rm != target_month:
            continue

        work_str = str(rec.get("work") or "").strip()
        dev_str = _normalize_device_name(rec.get("device"))
        dev_type = str(rec.get("dev_type") or "").strip() or "Прочая электроника"
        if not (work_str or dev_str):
            continue

        gross = int(rec.get("total_rub") or 0)
        if gross <= 0:
            gross = _parse_comp_money(rec.get("cost"))
        ext_m = str(rec.get("ext_master") or "").strip()
        ext_pay = max(0, int(rec.get("ext_payout") or 0)) if ext_m else 0
        our_net = max(0, gross - ext_pay) if gross > 0 else 0

        total_done += 1
        total_gross_rub += gross
        total_ext_payout_rub += ext_pay
        total_our_rev_rub += our_net
        if ext_m or ext_pay > 0:
            ext_jobs_count += 1

        active_days.add((ry, rm, rd))
        sn = str(rec.get("serial") or "").strip().lower()
        if sn:
            unique_serials.add(sn)

        types_counter[dev_type] += 1
        for wt in _extract_work_tokens(work_str):
            works_counter[wt] += 1

        cl_raw = str(rec.get("client") or "").strip()
        if cl_raw:
            clients_counter["Физ. лицо" if is_individual_client(cl_raw) else cl_raw] += 1

        for m_name in normalize_printer_masters(rec.get("master")):
            m_ent = masters_map.get(m_name)
            if m_ent is None:
                m_ent = {"total": 0, "gross_rub": 0, "payout_rub": 0, "our_rub": 0, "days": set()}
                masters_map[m_name] = m_ent
            m_ent["total"] += 1
            m_ent["gross_rub"] += gross
            m_ent["payout_rub"] += ext_pay
            m_ent["our_rub"] += our_net
            m_ent["days"].add((ry, rm, rd))

        if ext_m or ext_pay > 0:
            ek = ext_m or "Сторонний мастер"
            em_ent = ext_masters_map.get(ek)
            if em_ent is None:
                em_ent = {"master": ek, "jobs": 0, "gross_rub": 0, "payout_rub": 0, "our_rub": 0}
                ext_masters_map[ek] = em_ent
            em_ent["jobs"] += 1
            em_ent["gross_rub"] += gross
            em_ent["payout_rub"] += ext_pay
            em_ent["our_rub"] += our_net

        bucket_idx = (rm - 1) if is_year_mode else (rd - 1)
        if 0 <= bucket_idx < len(timeline):
            b = timeline[bucket_idx]
            b["total"] += 1
            b["gross_rub"] += gross
            b["payout_rub"] += ext_pay
            b["our_rub"] += our_net

    by_master = []
    denom = sum(v["total"] for v in masters_map.values()) or total_done
    for m_name, vals in masters_map.items():
        share = round((vals["total"] / denom) * 100.0, 1) if denom > 0 else 0.0
        m_days = len(vals["days"])
        m_avg = round(vals["total"] / m_days, 1) if m_days > 0 else 0.0
        by_master.append(
            {
                "master": m_name,
                "total": vals["total"],
                "gross_rub": vals["gross_rub"],
                "payout_rub": vals["payout_rub"],
                "our_rub": vals["our_rub"],
                "avg_per_day": m_avg,
                "share_pct": share,
            }
        )
    by_master.sort(key=lambda x: (-x["total"], x["master"].lower()))

    ext_payouts = sorted(ext_masters_map.values(), key=lambda x: (-x["payout_rub"], -x["jobs"], x["master"].lower()))

    days_cnt = len(active_days)
    avg_per_day = round(total_done / days_cnt, 1) if days_cnt > 0 else 0.0
    period_title = (
        f"Годовой отчёт: Компьютеры и электроника за {target_year} год"
        if is_year_mode
        else f"Месячный отчёт: Компьютеры и электроника — {MONTH_NAMES_RU[target_month - 1]} {target_year}"
    )

    return {
        "section": "computers",
        "mode": "year" if is_year_mode else "month",
        "year": target_year,
        "month": target_month,
        "period_title": period_title,
        "total_done": total_done,
        "total_gross_rub": total_gross_rub,
        "total_ext_payout_rub": total_ext_payout_rub,
        "total_our_rev_rub": total_our_rev_rub,
        "ext_jobs_count": ext_jobs_count,
        "unique_serials": len(unique_serials),
        "unique_clients": len(clients_counter),
        "active_days": days_cnt,
        "avg_per_day": avg_per_day,
        "by_master": by_master,
        "ext_payouts": ext_payouts,
        "timeline": timeline,
        "top_types": [{"name": k, "count": v} for k, v in types_counter.most_common(15)],
        "top_works": [{"name": k, "count": v} for k, v in works_counter.most_common(15)],
        "top_clients": [{"name": k, "count": v} for k, v in clients_counter.most_common(15)],
    }


def build_computer_report_print_html(
    report: Dict[str, Any],
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
) -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    fmt = lambda n: f"{int(n or 0):,} ₽".replace(",", " ")

    m_rows = []
    for m in report.get("by_master") or []:
        m_rows.append(
            f"<tr><td><b>{escape(str(m['master']))}</b></td>"
            f"<td style='text-align:center;'><b>{m['total']}</b></td>"
            f"<td style='text-align:right;'>{fmt(m['gross_rub'])}</td>"
            f"<td style='text-align:right;color:#B03A2E;'>{fmt(m['payout_rub'])}</td>"
            f"<td style='text-align:right;color:#145A32;'><b>{fmt(m['our_rub'])}</b></td>"
            f"<td style='text-align:center;'>{m['share_pct']:.1f}%</td></tr>"
        )

    ext_rows = []
    for e in report.get("ext_payouts") or []:
        ext_rows.append(
            f"<tr><td><b>{escape(str(e['master']))}</b></td>"
            f"<td style='text-align:center;'>{e['jobs']}</td>"
            f"<td style='text-align:right;'>{fmt(e['gross_rub'])}</td>"
            f"<td style='text-align:right;color:#B03A2E;'><b>{fmt(e['payout_rub'])}</b></td>"
            f"<td style='text-align:right;color:#145A32;'>{fmt(e['our_rub'])}</td></tr>"
        )
    ext_section = ""
    if ext_rows:
        ext_section = (
            "<h3>Сверка к выплате сторонним мастерам (2-й мастер)</h3>"
            "<table><thead><tr><th>2-й мастер</th><th>Заказов</th><th style='text-align:right;'>Итого клиенту</th>"
            "<th style='text-align:right;'>К выплате мастеру</th><th style='text-align:right;'>Наша выручка</th></tr></thead>"
            f"<tbody>{''.join(ext_rows)}</tbody></table>"
        )

    mo_section = ""
    if report.get("mode") == "year":
        tl_rows = []
        for b in report.get("timeline") or []:
            tl_rows.append(
                f"<tr><td>{escape(str(b['full_label']))}</td>"
                f"<td style='text-align:center;'>{b['total']}</td>"
                f"<td style='text-align:right;'>{fmt(b['gross_rub'])}</td>"
                f"<td style='text-align:right;color:#B03A2E;'>{fmt(b['payout_rub'])}</td>"
                f"<td style='text-align:right;color:#145A32;'><b>{fmt(b['our_rub'])}</b></td></tr>"
            )
        mo_section = (
            "<h3>Разбивка по месяцам</h3>"
            "<table><thead><tr><th>Месяц</th><th>Ремонтов</th><th style='text-align:right;'>Итого</th>"
            "<th style='text-align:right;'>2-му мастеру</th><th style='text-align:right;'>Наша выручка</th></tr></thead>"
            f"<tbody>{''.join(tl_rows)}</tbody></table>"
        )

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; font-size: 9pt; color: #1C2833; }}
h2 {{ margin: 0 0 4px 0; color: #7E5109; }}
h3 {{ margin: 14px 0 6px 0; color: #145A32; font-size: 10.5pt; }}
.sub {{ color: #566573; margin-bottom: 10px; }}
.kpi {{ width: 100%; border-collapse: separate; border-spacing: 6px; margin-bottom: 10px; }}
.kpi td {{ background: #FBF7F0; border: 1px solid #E5D4C0; border-radius: 6px; padding: 8px; text-align: center; }}
table {{ width: 100%; border-collapse: collapse; margin-bottom: 8px; }}
th {{ background: #935116; color: #FFFFFF; padding: 5px; border: 1px solid #B9770E; text-align: left; }}
td {{ padding: 5px; border: 1px solid #E5D4C0; }}
</style></head><body>
<h2>{escape(org_name)} — {escape(str(report.get('period_title') or ''))}</h2>
<div class="sub">Сформировано: {today_str}  •  Клиентов: {report.get('unique_clients', 0)}  •  Раб. дней: {report.get('active_days', 0)}</div>
<table class="kpi"><tr>
<td><div>Всего ремонтов</div><div style="font-size:14pt;font-weight:700;">{report.get('total_done', 0)}</div></td>
<td><div>Выручка (Итого)</div><div style="font-size:14pt;font-weight:700;">{fmt(report.get('total_gross_rub', 0))}</div></td>
<td><div>Выплаты 2-му мастеру</div><div style="font-size:14pt;font-weight:700;color:#B03A2E;">{fmt(report.get('total_ext_payout_rub', 0))}</div></td>
<td><div>Наша выручка</div><div style="font-size:14pt;font-weight:700;color:#145A32;">{fmt(report.get('total_our_rev_rub', 0))}</div></td>
</tr></table>
{ext_section}
<h3>Итоги по мастерам</h3>
<table><thead><tr><th>Мастер</th><th>Ремонтов</th><th style='text-align:right;'>Итого</th>
<th style='text-align:right;'>Отдать 2-му</th><th style='text-align:right;'>Наша выручка</th><th>Доля</th></tr></thead>
<tbody>{''.join(m_rows)}</tbody></table>
{mo_section}
</body></html>"""
