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
    Strictly excludes write-offs; counts 'Новый' as completed + refill;
    never includes billing status, typography, or COGS/profit.
    """
    is_year_mode = (mode == "year")
    target_year = int(year)
    target_month = max(1, min(12, int(month)))
    fid_filter = (file_id or "").strip()

    total_done = 0
    refills_total = 0
    new_count = 0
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
                "new_count": 0,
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
                "new_count": 0,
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
        if cls["is_new"]:
            new_count += 1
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
            m_ent = {"total": 0, "refills": 0, "repairs": 0, "new_count": 0}
            masters_map[master] = m_ent
        m_ent["total"] += 1
        if cls["is_refill"]:
            m_ent["refills"] += 1
        if cls["is_repair"]:
            m_ent["repairs"] += 1
        if cls["is_new"]:
            m_ent["new_count"] += 1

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
            if cls["is_new"]:
                b["new_count"] += 1

    by_master = []
    for m_name, vals in masters_map.items():
        share = round((vals["total"] / total_done) * 100.0, 1) if total_done > 0 else 0.0
        by_master.append(
            {
                "master": m_name,
                "total": vals["total"],
                "refills": vals["refills"],
                "repairs": vals["repairs"],
                "new_count": vals["new_count"],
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
        "mode": "year" if is_year_mode else "month",
        "year": target_year,
        "month": target_month,
        "period_title": period_title,
        "total_done": total_done,
        "refills_total": refills_total,
        "new_count": new_count,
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
    new_cnt = int(report.get("new_count") or 0)
    repairs_total = int(report.get("repairs_total") or 0)
    laser_cnt = int(report.get("laser_count") or 0)
    inkjet_cnt = int(report.get("inkjet_count") or 0)
    active_days = int(report.get("active_days") or 0)
    avg_day = report.get("avg_per_day") or 0.0

    # Masters rows
    master_rows = []
    for idx, m in enumerate(report.get("by_master") or []):
        bg = "#F8FCF9" if idx % 2 == 1 else "#FFFFFF"
        new_part = f" <span style='color:#5D7366;font-size:8pt;'>(в т.ч. нов.: {m['new_count']})</span>" if m["new_count"] > 0 else ""
        master_rows.append(
            f"<tr>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};font-weight:bold;'>{escape(m['master'])}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;font-weight:bold;color:#145A32;'>{m['total']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{m['refills']}{new_part}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:center;'>{m['repairs']}</td>"
            f"<td style='padding:5px 8px;border-bottom:1px solid #D5E2DA;background:{bg};text-align:right;color:#566573;'>{m['share_pct']:.1f}%</td>"
            f"</tr>"
        )
    if not master_rows:
        master_rows.append("<tr><td colspan='5' style='padding:12px;text-align:center;color:#7F8C8D;'>Нет данных за выбранный период</td></tr>")

    # Monthly breakdown table (for Year mode)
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
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Заправки (+ новые)</th>
            <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Ремонты</th>
          </tr>
          {"".join(m_rows)}
        </table>
        """

    # Top clients & models side-by-side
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
        <div style="font-size:8pt;color:#5D7366;font-weight:bold;">ЗАПРАВКИ (+ НОВЫЕ)</div>
        <div style="font-size:16pt;font-weight:bold;color:#145A32;">{refills_total}</div>
        <div style="font-size:7.8pt;color:#566573;">Новых в зачёте: {new_cnt}</div>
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
      <th style="text-align:center;padding:5px 8px;font-size:8.5pt;color:#145A32;border-bottom:1.5px solid #145A32;">Заправки (+ новые)</th>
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
