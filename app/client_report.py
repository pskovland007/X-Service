import json
import re
from datetime import datetime
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QDate, QMarginsF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPageLayout, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
from app.catalog_tab import find_matching_price_item
from app.config import AppConfig
from app.date_utils import date_sort_key, normalize_date_str, parse_date_tuple
from app.printers_tab import compute_printer_row_total
from app.reports_logic import MONTH_NAMES_RU, available_report_years
from app.typo_data import calc_order_total, format_order_works_summary, format_rub, parse_json_list
from app.widgets import FL_DISPLAY, LiveSearchBox, UnifiedDatePicker, UnifiedSelectBox

_PRIMARY_BTN_QSS = (
    "QPushButton { background-color: #198744; border: 1px solid #145A32; border-radius: 6px; "
    "color: #FFFFFF; font-weight: 700; padding: 0px 14px; }"
    "QPushButton:hover { background-color: #145A32; }"
    "QPushButton:pressed { background-color: #0E4325; }"
)

_ROLE_MODEL_TEXT = Qt.ItemDataRole.UserRole + 41
_ROLE_WORKS_TEXT = Qt.ItemDataRole.UserRole + 42


def _norm_client_key(name: str) -> str:
    s = str(name or "").strip()
    if is_individual_client(s):
        return "__fl__"
    return re.sub(r"\s+", " ", s).lower()


def _safe_int(val: Any) -> int:
    if isinstance(val, (int, float)):
        return max(0, int(round(val)))
    m = re.search(r"\d+", str(val or "").replace(" ", ""))
    return int(m.group(0)) if m else 0


def _parse_repairs_dict(raw: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def _clean_work_token(raw_tok: str) -> str:
    s = str(raw_tok or "").strip()
    if not s:
        return ""
    low = s.lower()
    # Normalize common shorthand / typos in historical sheets (e.g. 'запарвка хб', 'заправка ск', 'заправка 3190')
    if re.match(r"^(заправ|запарв)", low):
        if "оригинал" in low:
            return "Заправка (оригинал)"
        return "Заправка"
    if "магнит" in low:
        return "Магнитный вал"
    if "барабан" in low or "фотовал" in low:
        return "Барабан"
    if "ракел" in low:
        return "Ракель"
    if "ролик заряда" in low or "вал заряда" in low or low == "pcr":
        return "Ролик заряда"
    if "дозир" in low or "доз." in low:
        return "Дозирующее"
    if low == "чип":
        return "Чип"
    if "списат" in low:
        return "Списать"
    if "полн" in low:
        return "Полный"
    if "новый" in low:
        return "Новый"
    return s[0].upper() + s[1:]


def estimate_cartridge_breakdown(
    rec: Dict[str, Any],
    price_items: List[Dict[str, Any]],
    config: Optional[AppConfig] = None,
) -> Tuple[int, List[Tuple[str, int]]]:
    """
    Computes total price AND per-work breakdown [(work_label, price_rub), ...]
    using (1) manual model_price_links + Price list, (2) CatalogTab model_part_prices, (3) fuzzy Price match.
    """
    raw_work = str(rec.get("work") or "").strip()
    work_low = raw_work.lower()
    model_name = str(rec.get("cartridge") or "").strip()

    raw_tokens = [t.strip() for t in re.split(r"[,;]+", raw_work) if t.strip()]
    if "списат" in work_low:
        cleaned = [_clean_work_token(t) for t in raw_tokens] or ["Списать"]
        return 0, [(w, 0) for w in cleaned if w]

    links = {}
    local_pmap: Dict[str, Dict[str, int]] = {}
    if config is not None:
        raw_l = config.get("model_price_links")
        if isinstance(raw_l, dict):
            links = raw_l
        if hasattr(config, "get_model_part_prices"):
            local_pmap = config.get_model_part_prices(model_name) or {}

    matched, _is_man = find_matching_price_item(model_name, price_items, links)
    repairs = _parse_repairs_dict((matched or {}).get("repairs_json") or (matched or {}).get("repairs"))

    def _local_price(part_names: Tuple[str, ...]) -> int:
        for k, vals in local_pmap.items():
            kl = k.lower()
            if any(p in kl for p in part_names):
                v = _safe_int((vals or {}).get("price"))
                if v > 0:
                    return v
        return 0

    def _price_list_rep(rkey: str) -> int:
        entry = repairs.get(rkey)
        if isinstance(entry, dict):
            if entry.get("enabled", True):
                return _safe_int(entry.get("price"))
        elif isinstance(entry, (int, float, str)):
            return _safe_int(entry)
        return 0

    is_orig = "оригинал" in work_low
    refill_p = _local_price(("заправ",))
    if refill_p <= 0 and matched is not None:
        refill_p = _safe_int(
            matched.get("refill_orig_price")
            if is_orig and _safe_int(matched.get("refill_orig_price")) > 0
            else matched.get("refill_price")
        )

    breakdown: List[Tuple[str, int]] = []
    seen_labels = set()
    for tok in raw_tokens:
        lbl = _clean_work_token(tok)
        if not lbl:
            continue
        low = lbl.lower()
        if low in seen_labels:
            continue
        seen_labels.add(low)

        p_val = 0
        if low.startswith("заправка") or low == "новый":
            p_val = refill_p
        elif "барабан" in low:
            p_val = _local_price(("барабан", "фотовал")) or _price_list_rep("drum")
        elif "ракел" in low:
            p_val = _local_price(("ракел",)) or _price_list_rep("blade")
        elif "ролик заряда" in low or "вал заряда" in low:
            p_val = _local_price(("ролик заряда", "вал заряда", "pcr")) or _price_list_rep("pcr")
        elif "дозир" in low:
            p_val = _local_price(("дозир", "доз.")) or _price_list_rep("doctor")
        elif "магнит" in low:
            p_val = _local_price(("магнит",)) or _price_list_rep("mag_roller")
        elif "чип" in low:
            p_val = _local_price(("чип",)) or _price_list_rep("chip")
        elif "полн" in low:
            p_val = sum(
                _price_list_rep(rk) for rk in ("drum", "blade", "pcr", "doctor", "mag_roller")
            )
        breakdown.append((lbl, p_val))

    total = sum(p for _, p in breakdown)
    if total == 0 and refill_p > 0 and breakdown:
        # Fallback if work text was non-standard
        total = refill_p
    return total, breakdown


def format_works_parentheses(breakdown: List[Tuple[str, int]], with_prices: bool = False) -> str:
    if not breakdown:
        return ""
    parts: List[str] = []
    for lbl, price in breakdown:
        if with_prices and price > 0:
            parts.append(f"{lbl} {price} ₽")
        else:
            parts.append(lbl)
    return f"({', '.join(parts)})" if parts else ""


def _parse_printer_work_breakdown(work_text: str) -> List[Tuple[str, int]]:
    out: List[Tuple[str, int]] = []
    for seg in [s.strip() for s in re.split(r"[,;]+", str(work_text or "")) if s.strip()]:
        m = re.search(r"\(\s*(\d[\d\s]*)\s*\)", seg)
        if m:
            p = _safe_int(m.group(1))
            lbl = re.sub(r"\(\s*\d[\d\s]*\s*\)", "", seg).strip()
            out.append((lbl or seg, p))
        else:
            out.append((seg, 0))
    return out


def build_client_report_rows(
    cache_db: CacheDB,
    client_name: str,
    date_from: Tuple[int, int, int],
    date_to: Tuple[int, int, int],
    inc_cart: bool = True,
    inc_prn: bool = True,
    inc_typo: bool = True,
    only_unbilled_cart: bool = False,
    config: Optional[AppConfig] = None,
) -> List[Dict[str, Any]]:
    target_key = _norm_client_key(client_name)
    if not target_key:
        return []

    rows: List[Dict[str, Any]] = []

    if inc_cart:
        price_items = cache_db.get_price_items() if hasattr(cache_db, "get_price_items") else []
        for rec in cache_db.get_records_for_reports():
            if _norm_client_key(str(rec.get("org") or "")) != target_key:
                continue
            dt = parse_date_tuple(str(rec.get("date_str") or ""))
            if not dt or not (date_from <= dt <= date_to):
                continue
            if only_unbilled_cart and bool(rec.get("billed")):
                continue
            price, breakdown = estimate_cartridge_breakdown(rec, price_items, config=config)
            cart = str(rec.get("cartridge") or "").strip()
            rows.append(
                {
                    "date_str": normalize_date_str(str(rec.get("date_str") or "")),
                    "sort_key": date_sort_key(str(rec.get("date_str") or "")),
                    "section": "Картриджи",
                    "section_code": "cartridge",
                    "model_name": cart or "Картридж",
                    "work_breakdown": breakdown,
                    "ref_num": str(rec.get("number") or ""),
                    "qty": 1,
                    "unit_price": price,
                    "sum": price,
                    "billed": bool(rec.get("billed")),
                    "master": str(rec.get("master") or ""),
                    "raw_record": rec,
                }
            )

    if inc_prn:
        for rec in cache_db.get_printer_records_for_reports():
            if _norm_client_key(str(rec.get("client") or "")) != target_key:
                continue
            dt = parse_date_tuple(str(rec.get("date_str") or ""))
            if not dt or not (date_from <= dt <= date_to):
                continue
            if only_unbilled_cart and bool(rec.get("billed")):
                continue
            tot, _unk = compute_printer_row_total(str(rec.get("work") or ""), str(rec.get("cost") or ""))
            dev = str(rec.get("device") or "").strip() or "Техника"
            breakdown = _parse_printer_work_breakdown(str(rec.get("work") or ""))
            ref = str(rec.get("serial") or rec.get("receipt") or "")
            rows.append(
                {
                    "date_str": normalize_date_str(str(rec.get("date_str") or "")),
                    "sort_key": date_sort_key(str(rec.get("date_str") or "")),
                    "section": "Техника",
                    "section_code": "printer",
                    "model_name": dev,
                    "work_breakdown": breakdown,
                    "ref_num": ref,
                    "qty": 1,
                    "unit_price": tot,
                    "sum": tot,
                    "billed": bool(rec.get("billed")),
                    "master": str(rec.get("master") or ""),
                    "raw_record": rec,
                }
            )

    if inc_typo:
        for ord_rec in cache_db.get_typo_orders(status="", query=""):
            if ord_rec.get("deleted"):
                continue
            if _norm_client_key(str(ord_rec.get("client") or "")) != target_key:
                continue
            raw_dt = str(ord_rec.get("created_at") or "").split(" ")[0]
            dt = parse_date_tuple(raw_dt)
            if not dt or not (date_from <= dt <= date_to):
                continue
            items = parse_json_list(ord_rec.get("items_json"))
            tot = calc_order_total(items)
            breakdown = [
                (
                    f"{str(it.get('name') or '').strip()} ×{int(it.get('qty') or 1)}",
                    int(it.get("qty") or 1) * int(it.get("price") or 0),
                )
                for it in items
                if str(it.get("name") or "").strip()
            ]
            onum = int(ord_rec.get("order_num") or 0)
            rows.append(
                {
                    "date_str": normalize_date_str(raw_dt),
                    "sort_key": date_sort_key(raw_dt),
                    "section": "Типография",
                    "section_code": "typo",
                    "model_name": "Типография",
                    "work_breakdown": breakdown,
                    "ref_num": f"Заказ №{onum}" if onum else "",
                    "qty": 1,
                    "unit_price": tot,
                    "sum": tot,
                    "billed": False,
                    "master": str(ord_rec.get("created_by_name") or ""),
                    "raw_record": ord_rec,
                }
            )

    rows.sort(key=lambda r: (r["sort_key"], r["section_code"], r["model_name"].lower()))
    return rows


def aggregate_rows_by_quantity(raw_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Accurate Quantity-mode grouping:
    - Cartridges with repairs are grouped by model as separate clean lines:
        e.g. '85A (Заправка) | 7 | 400 ₽ | 2 800 ₽', then '85A (Барабан) | 2 | 500 ₽ | 1 000 ₽',
        '85A (Дозирующее) | 1 | 200 ₽ | 200 ₽', followed by the next model with repairs.
    - Cartridges without repairs appear as a single refill line per model (no averaged/distorted prices!).
    - Write-offs ('Списать') are excluded from quantity billing lines.
    - Equipment & Typography rows are summed cleanly by model/section.
    """
    cart_models: Dict[str, Dict[str, Any]] = {}
    other_buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}
    other_order: List[Tuple[str, str]] = []

    for r in raw_rows:
        sec_code = str(r.get("section_code") or "cartridge")
        m_disp = str(r.get("model_name") or "").strip() or "Без названия"
        m_key = re.sub(r"\s+", " ", m_disp).lower()

        if sec_code == "cartridge":
            breakdown = list(r.get("work_breakdown") or [])
            if not breakdown:
                # Fallback if work text was empty
                p_fallback = int(r.get("unit_price") or 0)
                breakdown = [("Заправка", p_fallback)]

            # Filter out pure write-off tokens ('Списать')
            eff_items = [(lbl, int(pr or 0)) for lbl, pr in breakdown if "списат" not in str(lbl or "").lower()]
            if not eff_items:
                continue

            if m_key not in cart_models:
                cart_models[m_key] = {
                    "model_name": m_disp,
                    "works": {},       # work_key -> {label, is_refill, qty, unit_price, sum}
                    "work_order": [],
                    "has_repairs": False,
                    "total_cart_count": 0,
                }
            cm = cart_models[m_key]
            if sum(1 for ch in m_disp if ch.isupper()) > sum(1 for ch in cm["model_name"] if ch.isupper()):
                cm["model_name"] = m_disp
            cm["total_cart_count"] += 1

            for lbl, pr in eff_items:
                l_low = lbl.strip().lower()
                is_ref = l_low.startswith("заправка") or l_low == "новый"
                norm_lbl = "Заправка (оригинал)" if "оригинал" in l_low else ("Заправка" if is_ref else lbl.strip())
                w_key = norm_lbl.lower()
                if not is_ref:
                    cm["has_repairs"] = True
                if w_key not in cm["works"]:
                    cm["works"][w_key] = {
                        "label": norm_lbl,
                        "is_refill": is_ref,
                        "qty": 0,
                        "unit_price": pr,
                        "sum": 0,
                    }
                    cm["work_order"].append(w_key)
                wb = cm["works"][w_key]
                wb["qty"] += 1
                if wb["unit_price"] == 0 and pr > 0:
                    wb["unit_price"] = pr
                wb["sum"] += pr
        else:
            bkey = (sec_code, m_key)
            if bkey not in other_buckets:
                other_buckets[bkey] = {
                    "model_name": m_disp,
                    "work_label": "",
                    "section_code": sec_code,
                    "section": str(r.get("section") or ""),
                    "qty": 0,
                    "sum": 0,
                    "unit_price": 0,
                }
                other_order.append(bkey)
            ob = other_buckets[bkey]
            q = max(1, int(r.get("qty") or 1))
            s = int(r.get("sum") or 0)
            ob["qty"] += q
            ob["sum"] += s

    # Order cartridge models: models WITH repairs first (sorted by count desc), then models WITHOUT repairs
    sorted_models = sorted(
        cart_models.values(),
        key=lambda cm: (0 if cm["has_repairs"] else 1, -int(cm["total_cart_count"]), cm["model_name"].lower()),
    )

    out: List[Dict[str, Any]] = []
    for cm in sorted_models:
        m_name = cm["model_name"]
        # Within each model: Заправка first, then repairs in order
        w_entries = [cm["works"][wk] for wk in cm["work_order"]]
        w_entries.sort(key=lambda w: (0 if w["is_refill"] else 1, -int(w["qty"]), w["label"].lower()))
        for w in w_entries:
            u_price = int(w["unit_price"] or 0)
            if u_price <= 0 and w["sum"] > 0:
                u_price = int(round(w["sum"] / max(1, w["qty"])))
            out.append(
                {
                    "model_name": m_name,
                    "work_label": f"({w['label']})" if (cm["has_repairs"] or not w["is_refill"]) else "(Заправка)",
                    "section_code": "cartridge",
                    "section": "Картриджи",
                    "qty": int(w["qty"]),
                    "unit_price": u_price,
                    "sum": int(w["sum"]),
                }
            )

    for ok in other_order:
        ob = other_buckets[ok]
        ob["unit_price"] = int(round(ob["sum"] / max(1, ob["qty"]))) if ob["sum"] > 0 else 0
        out.append(ob)

    return out


def build_client_report_html(
    rows: List[Dict[str, Any]],
    client_name: str,
    period_title: str,
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
    view_mode: str = "date",
    with_prices: bool = False,
) -> str:
    """Clean A4 print/PDF report with NO 'Раздел' column and handsome bold-model formatting."""
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    grand_total = sum(int(r.get("sum") or 0) for r in rows)
    total_qty = sum(int(r.get("qty") or 1) for r in rows)
    tr_list: List[str] = []

    if view_mode == "qty":
        for idx, r in enumerate(rows, start=1):
            bg = "#F7FBF8" if idx % 2 == 0 else "#FFFFFF"
            td = f"padding:6px 8px;border-bottom:1px solid #D5E2DA;font-size:9pt;background:{bg};vertical-align:middle;"
            p_val = int(r.get("unit_price") or 0)
            s_val = int(r.get("sum") or 0)
            tr_list.append(
                f"<tr>"
                f"<td style='{td}text-align:center;color:#566573;width:34px;'>{idx}</td>"
                f"<td style='{td}'><b style='color:#145A32;'>{escape(str(r.get('model_name') or ''))}</b>"
                + (f" <span style='color:#4D5656;'>{escape(str(r.get('work_label') or ''))}</span>" if r.get('work_label') else "")
                + "</td>"
                f"<td style='{td}text-align:center;font-weight:bold;width:72px;'>{int(r.get('qty') or 1)}</td>"
                f"<td style='{td}text-align:right;white-space:nowrap;width:96px;'>{format_rub(p_val) if p_val else '—'}</td>"
                f"<td style='{td}text-align:right;white-space:nowrap;font-weight:bold;color:#145A32;width:108px;'>{format_rub(s_val) if s_val else '—'}</td>"
                f"</tr>"
            )
        thead_html = (
            "<th style='text-align:center;padding:6px 6px;font-size:8.5pt;background:#145A32;color:#FFFFFF;'>№</th>"
            "<th style='text-align:left;padding:6px 8px;font-size:8.5pt;background:#145A32;color:#FFFFFF;'>Модель</th>"
            "<th style='text-align:center;padding:6px 6px;font-size:8.5pt;background:#145A32;color:#FFFFFF;'>Кол-во</th>"
            "<th style='text-align:right;padding:6px 8px;font-size:8.5pt;background:#145A32;color:#FFFFFF;'>Цена</th>"
            "<th style='text-align:right;padding:6px 8px;font-size:8.5pt;background:#145A32;color:#FFFFFF;'>Сумма</th>"
        )
        colspan_tot = 4
    else:
        for idx, r in enumerate(rows, start=1):
            bg = "#F7FBF8" if idx % 2 == 0 else "#FFFFFF"
            td = f"padding:5px 7px;border-bottom:1px solid #D5E2DA;font-size:8.7pt;background:{bg};vertical-align:top;"
            p_val = int(r.get("unit_price") or 0)
            s_val = int(r.get("sum") or 0)
            model_html = f"<b style='color:#145A32;'>{escape(str(r.get('model_name') or ''))}</b>"
            works_str = format_works_parentheses(r.get("work_breakdown") or [], with_prices=with_prices)
            works_html = f" <span style='color:#4D5656;'>{escape(works_str)}</span>" if works_str else ""
            tr_list.append(
                f"<tr>"
                f"<td style='{td}text-align:center;color:#566573;'>{idx}</td>"
                f"<td style='{td}white-space:nowrap;text-align:center;'>{escape(str(r.get('date_str') or ''))}</td>"
                f"<td style='{td}'>{model_html}{works_html}</td>"
                f"<td style='{td}white-space:nowrap;font-family:Consolas,monospace;font-size:8.2pt;'>{escape(str(r.get('ref_num') or '—'))}</td>"
                f"<td style='{td}text-align:center;'>{int(r.get('qty') or 1)}</td>"
                f"<td style='{td}text-align:right;white-space:nowrap;'>{format_rub(p_val) if p_val else '—'}</td>"
                f"<td style='{td}text-align:right;white-space:nowrap;font-weight:bold;color:#145A32;'>{format_rub(s_val) if s_val else '—'}</td>"
                f"</tr>"
            )
        thead_html = (
            "<th style='text-align:center;padding:6px 5px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>№</th>"
            "<th style='text-align:center;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>Дата</th>"
            "<th style='text-align:left;padding:6px 7px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>Выполненные работы</th>"
            "<th style='text-align:left;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>№ / S/n</th>"
            "<th style='text-align:center;padding:6px 5px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>Кол-во</th>"
            "<th style='text-align:right;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>Цена</th>"
            "<th style='text-align:right;padding:6px 7px;font-size:8.3pt;background:#145A32;color:#FFFFFF;'>Сумма</th>"
        )
        colspan_tot = 6

    mode_lbl = "Сводка по количеству" if view_mode == "qty" else "Реестр по датам"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 8px 10px; }}</style>
</head><body>
  <div style="font-size:13pt;font-weight:bold;color:#145A32;margin-bottom:2px;">{escape(org_name)} — Реестр выполненных работ</div>
  <div style="font-size:9.5pt;margin-bottom:4px;">
    Клиент: <b>{escape(client_name)}</b> &nbsp;•&nbsp; Период: <b>{escape(period_title)}</b>
  </div>
  <div style="font-size:8.3pt;color:#566573;margin-bottom:10px;">
    {mode_lbl} &nbsp;•&nbsp; Всего единиц: <b>{total_qty}</b> &nbsp;•&nbsp; Сформировано: {today_str}
  </div>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
    <thead><tr>{thead_html}</tr></thead>
    <tbody>
      {"".join(tr_list)}
      <tr>
        <td colspan="{colspan_tot}" style="padding:8px 8px;text-align:right;font-size:10pt;font-weight:bold;background:#EAFAF1;border-top:2px solid #145A32;">
          ИТОГО К ОПЛАТЕ:
        </td>
        <td style="padding:8px 8px;text-align:right;font-size:10.5pt;font-weight:bold;color:#145A32;background:#EAFAF1;border-top:2px solid #145A32;white-space:nowrap;">
          {format_rub(grand_total)}
        </td>
      </tr>
    </tbody>
  </table>
</body></html>"""


def export_client_report_xlsx(
    path: str,
    rows: List[Dict[str, Any]],
    client_name: str,
    period_title: str,
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
    view_mode: str = "date",
    with_prices: bool = False,
) -> None:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Отчёт по клиенту"

    ws["A1"] = f"{org_name} — Реестр выполненных работ"
    ws["A1"].font = Font(name="Segoe UI", size=12, bold=True, color="145A32")
    ws["A2"] = f"Клиент: {client_name}   |   Период: {period_title}"
    ws["A2"].font = Font(name="Segoe UI", size=10, bold=True)

    hdr_fill = PatternFill("solid", fgColor="145A32")
    hdr_font = Font(name="Segoe UI", size=9.5, bold=True, color="FFFFFF")
    zebra_fill = PatternFill("solid", fgColor="F5FAF7")
    thin = Side(style="thin", color="CFDAD2")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    start_row = 4
    ws.row_dimensions[start_row].height = 24

    if view_mode == "qty":
        headers = ["№", "Модель", "Кол-во", "Цена, ₽", "Сумма, ₽"]
        widths = (6, 36, 10, 14, 15)
        sum_col_idx = 5
        sum_col_letter = "E"
        qty_col_letter = "C"
        price_col_letter = "D"
    else:
        headers = ["№", "Дата", "Выполненные работы", "№ / S/n", "Кол-во", "Цена, ₽", "Сумма, ₽"]
        widths = (6, 13, 50, 16, 9, 13, 14)
        sum_col_idx = 7
        sum_col_letter = "G"
        qty_col_letter = "E"
        price_col_letter = "F"

    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c_idx, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    for idx, r in enumerate(rows, start=1):
        rr = start_row + idx
        qty = int(r.get("qty") or 1)
        price = int(r.get("unit_price") or 0)
        if view_mode == "qty":
            w_lbl = str(r.get("work_label") or "").strip()
            m_full = f"{r.get('model_name') or ''} {w_lbl}".strip()
            vals = [idx, m_full, qty, price, f"={qty_col_letter}{rr}*{price_col_letter}{rr}"]
            center_cols = (1, 3)
            money_cols = (4, 5)
        else:
            w_str = format_works_parentheses(r.get("work_breakdown") or [], with_prices=with_prices)
            desc = f"{r.get('model_name') or ''} {w_str}".strip()
            vals = [
                idx,
                str(r.get("date_str") or ""),
                desc,
                str(r.get("ref_num") or ""),
                qty,
                price,
                f"={qty_col_letter}{rr}*{price_col_letter}{rr}",
            ]
            center_cols = (1, 2, 5)
            money_cols = (6, 7)

        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=rr, column=c_idx, value=val)
            cell.font = Font(name="Segoe UI", size=9.5, bold=(view_mode == "qty" and c_idx == 2))
            cell.border = border
            if idx % 2 == 0:
                cell.fill = zebra_fill
            if c_idx in center_cols:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c_idx in money_cols:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "#,##0"
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    tot_row = start_row + len(rows) + 1
    ws.row_dimensions[tot_row].height = 24
    ws.cell(row=tot_row, column=sum_col_idx - 1, value="ИТОГО:").font = Font(name="Segoe UI", size=10, bold=True)
    ws.cell(row=tot_row, column=sum_col_idx - 1).alignment = Alignment(horizontal="right", vertical="center")
    tot_cell = ws.cell(
        row=tot_row,
        column=sum_col_idx,
        value=f"=SUM({sum_col_letter}{start_row + 1}:{sum_col_letter}{tot_row - 1})" if rows else 0,
    )
    tot_cell.font = Font(name="Segoe UI", size=10.5, bold=True, color="145A32")
    tot_cell.fill = PatternFill("solid", fgColor="EAFAF1")
    tot_cell.number_format = "#,##0"
    tot_cell.alignment = Alignment(horizontal="right", vertical="center")
    tot_cell.border = border

    ws.freeze_panes = "A5"
    for c_idx, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c_idx)].width = w

    wb.save(path)


class _ClientDescDelegate(QStyledItemDelegate):
    """Draws bold Model + muted works in parentheses cleanly without ugly cell focus squares."""

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        opt.state &= ~QStyle.StateFlag.State_HasFocus
        model_txt = str(index.data(_ROLE_MODEL_TEXT) or "")
        if not model_txt:
            super().paint(painter, opt, index)
            return

        self.initStyleOption(opt, index)
        works_txt = str(index.data(_ROLE_WORKS_TEXT) or "")
        is_sel = bool(opt.state & QStyle.StateFlag.State_Selected)

        painter.save()
        style = opt.widget.style() if opt.widget is not None else None
        if style is not None:
            opt_bg = QStyleOptionViewItem(opt)
            opt_bg.text = ""
            ce_item = getattr(getattr(QStyle, "ControlElement", QStyle), "CE_ItemViewItem")
            style.drawControl(ce_item, opt_bg, painter, opt.widget)

        r = opt.rect.adjusted(8, 1, -8, -1)
        f_bold = QFont(opt.font)
        f_bold.setBold(True)
        fm_b = QFontMetrics(f_bold)
        m_w = fm_b.horizontalAdvance(model_txt)

        painter.setFont(f_bold)
        painter.setPen(opt.palette.highlightedText().color() if is_sel else QColor("#145A32"))
        painter.drawText(QRect(r.left(), r.top(), min(r.width(), m_w + 4), r.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), model_txt)

        if works_txt and r.width() > m_w + 10:
            rem_x = r.left() + m_w + 7
            rem_w = max(10, r.right() - rem_x)
            f_reg = QFont(opt.font)
            f_reg.setBold(False)
            fm_r = QFontMetrics(f_reg)
            elided = fm_r.elidedText(works_txt, Qt.TextElideMode.ElideRight, rem_w)
            painter.setFont(f_reg)
            painter.setPen(opt.palette.highlightedText().color() if is_sel else QColor("#4D5656"))
            painter.drawText(QRect(rem_x, r.top(), rem_w, r.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)

        painter.restore()


class _ClientPrintPreviewDialog(QDialog):
    def __init__(self, html: str, default_pdf: str, parent=None):
        super().__init__(parent)
        self._html = html
        self._default_pdf = default_pdf
        self.setWindowTitle("Реестр работ по клиенту — Печать / PDF")
        self.resize(880, 660)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        browser = QTextBrowser()
        browser.setHtml(html)
        browser.setStyleSheet("background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px;")
        root.addWidget(browser, 1)

        btns = QHBoxLayout()
        b_pdf = QPushButton("Сохранить в PDF...")
        b_pdf.clicked.connect(self._save_pdf)
        b_print = QPushButton("Печать...")
        b_print.setStyleSheet(_PRIMARY_BTN_QSS)
        b_print.clicked.connect(self._print_now)
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.reject)
        btns.addWidget(b_pdf)
        btns.addWidget(b_print)
        btns.addStretch(1)
        btns.addWidget(b_close)
        root.addLayout(btns)

    @staticmethod
    def _configure(printer: QPrinter) -> None:
        try:
            printer.setPageMargins(QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)
        except Exception:
            pass

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._configure(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)
            self.accept()

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить реестр в PDF", self._default_pdf, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self._configure(printer)
        doc = QTextDocument()
        doc.setHtml(self._html)
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Файл сохранён:\n{path}")


class ClientReportWidget(QWidget):
    """Monthly / custom-period statement by client across Cartridges, Equipment, and Typography."""

    billed_changed = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._raw_rows: List[Dict[str, Any]] = []
        self._display_rows: List[Dict[str, Any]] = []
        self._view_mode: str = "date"  # "date" | "qty"
        self._filling_table: bool = False
        self._build_ui()
        self.refresh_clients()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        flt_card = QFrame()
        flt_card.setObjectName("ReportCard")
        fl = QVBoxLayout(flt_card)
        fl.setContentsMargins(12, 10, 12, 10)
        fl.setSpacing(8)

        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(QLabel("<b>Клиент:</b>"))
        self.client_box = LiveSearchBox(
            placeholder="Выберите организацию или Физ. лицо...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.client_box.setMinimumWidth(210)
        self.client_box.itemSelected.connect(lambda _t="": self.recalculate())

        self.period_box = UnifiedSelectBox(min_width=145, fixed_width=156, accent_hex="#198744")
        self.period_box.addItem("Прошлый месяц", "prev_month")
        self.period_box.addItem("Текущий месяц", "cur_month")
        self.period_box.addItem("Выбранный месяц", "pick_month")
        self.period_box.addItem("Произвольный период", "custom")
        self.period_box.setCurrentIndex(1)
        self.period_box.currentIndexChanged.connect(lambda _i=0: self._on_period_mode_changed())

        self.month_box = UnifiedSelectBox(min_width=110, fixed_width=118, accent_hex="#198744")
        for idx, m_name in enumerate(MONTH_NAMES_RU, start=1):
            self.month_box.addItem(m_name, idx)
        self.month_box.setCurrentIndex(max(0, datetime.now().month - 1))
        self.month_box.currentIndexChanged.connect(lambda _i=0: self.recalculate())

        self.year_box = UnifiedSelectBox(min_width=82, fixed_width=88, accent_hex="#198744")
        self.year_box.currentIndexChanged.connect(lambda _i=0: self.recalculate())

        now_q = QDate.currentDate()
        self.date_from_picker = UnifiedDatePicker(QDate(now_q.year(), now_q.month(), 1))
        self.date_to_picker = UnifiedDatePicker(now_q)
        self.date_from_picker.dateChanged.connect(lambda _d=None: self.recalculate())
        self.date_to_picker.dateChanged.connect(lambda _d=None: self.recalculate())
        self.lbl_dash = QLabel("—")

        btn_build = QPushButton("Сформировать")
        btn_build.setStyleSheet(_PRIMARY_BTN_QSS)
        btn_build.setFixedHeight(28)
        btn_build.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_build.clicked.connect(lambda _=False: self.recalculate())

        r1.addWidget(self.client_box, 1)
        r1.addWidget(QLabel("Период:"))
        r1.addWidget(self.period_box)
        r1.addWidget(self.month_box)
        r1.addWidget(self.year_box)
        r1.addWidget(self.date_from_picker)
        r1.addWidget(self.lbl_dash)
        r1.addWidget(self.date_to_picker)
        r1.addWidget(btn_build)
        fl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        self.chk_cart = QCheckBox("Картриджи")
        self.chk_cart.setChecked(True)
        self.chk_prn = QCheckBox("Техника")
        self.chk_prn.setChecked(True)
        self.chk_typo = QCheckBox("Типография")
        self.chk_typo.setChecked(True)
        self.chk_unbilled = QCheckBox("Без счёта")
        self.chk_unbilled.setChecked(False)
        self.chk_with_prices = QCheckBox("С ценами")
        self.chk_with_prices.setChecked(False)
        self.chk_with_prices.setToolTip("Показывать стоимость каждой выполненной работы в скобках")

        for cb in (self.chk_cart, self.chk_prn, self.chk_typo, self.chk_unbilled):
            cb.toggled.connect(lambda _c=False: self.recalculate())
            r2.addWidget(cb)
        self.chk_with_prices.toggled.connect(lambda _c=False: self._render_table())
        r2.addWidget(self.chk_with_prices)

        r2.addStretch(1)

        # Mode toggle: По датам / По количеству
        mode_seg = QFrame()
        mode_seg.setObjectName("ReportSegFrame")
        ms_lay = QHBoxLayout(mode_seg)
        ms_lay.setContentsMargins(3, 2, 3, 2)
        ms_lay.setSpacing(3)
        self.view_mode_grp = QButtonGroup(self)
        self.view_mode_grp.setExclusive(True)

        self.btn_mode_date = QPushButton("Дата")
        self.btn_mode_date.setCheckable(True)
        self.btn_mode_date.setChecked(True)
        self.btn_mode_date.setProperty("repSeg", True)
        self.btn_mode_date.setFixedHeight(24)
        self.btn_mode_date.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_date.clicked.connect(lambda _=False: self._set_view_mode("date"))

        self.btn_mode_qty = QPushButton("Количество")
        self.btn_mode_qty.setCheckable(True)
        self.btn_mode_qty.setProperty("repSeg", True)
        self.btn_mode_qty.setFixedHeight(24)
        self.btn_mode_qty.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_qty.clicked.connect(lambda _=False: self._set_view_mode("qty"))

        self.view_mode_grp.addButton(self.btn_mode_date)
        self.view_mode_grp.addButton(self.btn_mode_qty)
        ms_lay.addWidget(self.btn_mode_date)
        ms_lay.addWidget(self.btn_mode_qty)
        r2.addWidget(mode_seg)

        self.btn_bill = QPushButton("Выставить счёт")
        self.btn_bill.setFixedHeight(28)
        self.btn_bill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bill.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; border-radius: 5px; padding: 0px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #D4EFDF; }"
            "QPushButton:disabled { background: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_bill.clicked.connect(lambda _=False: self._mark_report_items_billed())

        self.btn_xlsx = QPushButton("Excel (.xlsx)")
        self.btn_xlsx.setFixedHeight(28)
        self.btn_xlsx.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_xlsx.clicked.connect(lambda _=False: self._export_xlsx())

        self.btn_pdf = QPushButton("Печать / PDF")
        self.btn_pdf.setFixedHeight(28)
        self.btn_pdf.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pdf.clicked.connect(lambda _=False: self._open_print_preview())

        r2.addWidget(self.btn_bill)
        r2.addWidget(self.btn_xlsx)
        r2.addWidget(self.btn_pdf)
        fl.addLayout(r2)

        root.addWidget(flt_card)

        tbl_card = QFrame()
        tbl_card.setObjectName("ReportCard")
        tl = QVBoxLayout(tbl_card)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(6)

        hint = QLabel("Цены подставляются из Прайса и Справочника. Любую цену в столбце «Цена (₽)» можно поправить двойным кликом перед печатью или выгрузкой.")
        hint.setStyleSheet("color: #5D7366; font-size: 8.6pt; background: transparent;")
        tl.addWidget(hint)

        self.tbl = QTableWidget(0, 7)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(28)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setItemDelegate(_ClientDescDelegate(self.tbl))
        self.tbl.setStyleSheet("QTableWidget { outline: 0; } QTableWidget::item:focus { outline: none; border: none; }")
        self.tbl.itemChanged.connect(self._on_table_item_changed)
        tl.addWidget(self.tbl, 1)

        foot = QHBoxLayout()
        self.summary_lbl = QLabel("Выберите клиента и период для формирования отчёта.")
        self.summary_lbl.setStyleSheet("color: #34495E; font-size: 9.2pt; font-weight: 600; background: transparent;")
        self.total_lbl = QLabel("Итого: 0 ₽")
        self.total_lbl.setStyleSheet("color: #145A32; font-size: 12pt; font-weight: 800; background: transparent;")
        foot.addWidget(self.summary_lbl, 1)
        foot.addWidget(self.total_lbl)
        tl.addLayout(foot)

        root.addWidget(tbl_card, 1)
        self._on_period_mode_changed()

    def _set_view_mode(self, mode: str) -> None:
        self._view_mode = "qty" if mode == "qty" else "date"
        self.chk_with_prices.setVisible(self._view_mode == "date")
        self._rebuild_display_rows()
        self._render_table()
        _d1, _d2, period_lbl = self._resolve_period()
        self._update_totals(period_lbl)

    def refresh_clients(self) -> None:
        orgs = self.cache_db.get_all_orgs(by_frequency=True)
        self.client_box.set_items(orgs, keep_text=True)

        years = available_report_years(self.cache_db.get_records_for_reports())
        cur_y = self.year_box.currentData()
        self.year_box.blockSignals(True)
        self.year_box.clear()
        for y in years:
            self.year_box.addItem(str(y), y)
        idx = self.year_box.findData(cur_y if cur_y else datetime.now().year)
        self.year_box.setCurrentIndex(idx if idx >= 0 else 0)
        self.year_box.blockSignals(False)

    def _on_period_mode_changed(self) -> None:
        mode = str(self.period_box.currentData() or "cur_month")
        is_pick = mode == "pick_month"
        is_custom = mode == "custom"
        self.month_box.setVisible(is_pick)
        self.year_box.setVisible(is_pick)
        self.date_from_picker.setVisible(is_custom)
        self.lbl_dash.setVisible(is_custom)
        self.date_to_picker.setVisible(is_custom)
        self.recalculate()

    def _resolve_period(self) -> Tuple[Tuple[int, int, int], Tuple[int, int, int], str]:
        mode = str(self.period_box.currentData() or "cur_month")
        now = datetime.now()
        if mode == "prev_month":
            y = now.year if now.month > 1 else now.year - 1
            m = now.month - 1 if now.month > 1 else 12
            return (y, m, 1), (y, m, 31), f"{MONTH_NAMES_RU[m - 1]} {y}"
        if mode == "cur_month":
            return (now.year, now.month, 1), (now.year, now.month, 31), f"{MONTH_NAMES_RU[now.month - 1]} {now.year}"
        if mode == "pick_month":
            y = int(self.year_box.currentData() or now.year)
            m = int(self.month_box.currentData() or now.month)
            return (y, m, 1), (y, m, 31), f"{MONTH_NAMES_RU[m - 1]} {y}"
        d1 = self.date_from_picker.date()
        d2 = self.date_to_picker.date()
        t1 = (d1.year(), d1.month(), d1.day())
        t2 = (d2.year(), d2.month(), d2.day())
        if t1 > t2:
            t1, t2 = t2, t1
        return t1, t2, f"{d1.toString('dd.MM.yyyy')} — {d2.toString('dd.MM.yyyy')}"

    def _rebuild_display_rows(self) -> None:
        if self._view_mode == "qty":
            self._display_rows = aggregate_rows_by_quantity(self._raw_rows)
        else:
            self._display_rows = list(self._raw_rows)

    def recalculate(self) -> None:
        client = self.client_box.text().strip()
        d1, d2, period_lbl = self._resolve_period()
        if not client:
            self._raw_rows = []
            self._display_rows = []
            self._render_table()
            self.summary_lbl.setText("Выберите клиента для формирования реестра работ.")
            self.total_lbl.setText("Итого: 0 ₽")
            self.btn_bill.setEnabled(False)
            self.btn_bill.setText("Выставить счёт")
            return

        self._raw_rows = build_client_report_rows(
            self.cache_db,
            client_name=client,
            date_from=d1,
            date_to=d2,
            inc_cart=self.chk_cart.isChecked(),
            inc_prn=self.chk_prn.isChecked(),
            inc_typo=self.chk_typo.isChecked(),
            only_unbilled_cart=self.chk_unbilled.isChecked(),
            config=self.config,
        )
        self._rebuild_display_rows()
        self._render_table()
        self._update_totals(period_lbl)

    def _render_table(self) -> None:
        self._filling_table = True
        try:
            _if = getattr(Qt, "ItemFlag", Qt)
            ro_flags = _if.ItemIsEnabled | _if.ItemIsSelectable
            ed_flags = ro_flags | _if.ItemIsEditable
            hdr = self.tbl.horizontalHeader()

            if self._view_mode == "qty":
                self.tbl.setColumnCount(4)
                self.tbl.setHorizontalHeaderLabels(["Модель", "Кол-во", "Цена (₽)", "Сумма (₽)"])
                hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
                for c, w in ((1, 88), (2, 110), (3, 120)):
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
                    self.tbl.setColumnWidth(c, w)
                self.tbl.setRowCount(len(self._display_rows))
                for r_i, row in enumerate(self._display_rows):
                    w_lbl = str(row.get("work_label") or "")
                    it0 = QTableWidgetItem(f"{row['model_name']} {w_lbl}".strip())
                    it0.setFlags(ro_flags)
                    it0.setData(_ROLE_MODEL_TEXT, str(row["model_name"]))
                    it0.setData(_ROLE_WORKS_TEXT, w_lbl)

                    it1 = QTableWidgetItem(str(int(row["qty"] or 1)))
                    it1.setFlags(ro_flags)
                    it1.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                    f1 = it1.font()
                    f1.setBold(True)
                    it1.setFont(f1)

                    it2 = QTableWidgetItem(str(int(row["unit_price"] or 0)))
                    it2.setFlags(ed_flags)
                    it2.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))

                    s_val = int(row["sum"] or 0)
                    it3 = QTableWidgetItem(format_rub(s_val) if s_val else "—")
                    it3.setFlags(ro_flags)
                    it3.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    f3 = it3.font()
                    f3.setBold(True)
                    it3.setFont(f3)
                    it3.setForeground(QColor("#145A32"))

                    self.tbl.setItem(r_i, 0, it0)
                    self.tbl.setItem(r_i, 1, it1)
                    self.tbl.setItem(r_i, 2, it2)
                    self.tbl.setItem(r_i, 3, it3)
            else:
                self.tbl.setColumnCount(7)
                self.tbl.setHorizontalHeaderLabels(
                    ["Дата", "Выполненные работы", "№ / S/n", "Кол-во", "Цена (₽)", "Сумма (₽)", "Счёт"]
                )
                hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
                for c, w in ((0, 92), (2, 108), (3, 60), (4, 92), (5, 98), (6, 84)):
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
                    self.tbl.setColumnWidth(c, w)
                self.tbl.setRowCount(len(self._display_rows))
                with_p = self.chk_with_prices.isChecked()
                for r_i, row in enumerate(self._display_rows):
                    w_paren = format_works_parentheses(row.get("work_breakdown") or [], with_prices=with_p)
                    vals = [
                        str(row["date_str"]),
                        f"{row['model_name']} {w_paren}".strip(),
                        str(row["ref_num"] or "—"),
                        str(row["qty"]),
                        str(int(row["unit_price"] or 0)),
                        format_rub(int(row["sum"] or 0)) if int(row["sum"] or 0) else "—",
                        "Выставлен" if row.get("billed") else ("—" if row["section_code"] == "typo" else "Нет"),
                    ]
                    for c_i, val in enumerate(vals):
                        it = QTableWidgetItem(val)
                        it.setFlags(ed_flags if c_i == 4 else ro_flags)
                        if c_i == 1:
                            it.setData(_ROLE_MODEL_TEXT, str(row["model_name"]))
                            it.setData(_ROLE_WORKS_TEXT, w_paren)
                        if c_i in (0, 3, 6):
                            it.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                        elif c_i in (4, 5):
                            it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                        if c_i == 5:
                            f = it.font()
                            f.setBold(True)
                            it.setFont(f)
                            it.setForeground(QColor("#145A32"))
                        elif c_i == 6 and row.get("billed"):
                            it.setBackground(QColor("#92D050"))
                            it.setForeground(QColor("#145A32"))
                        self.tbl.setItem(r_i, c_i, it)
        finally:
            self._filling_table = False

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._filling_table:
            return
        price_col = 2 if self._view_mode == "qty" else 4
        sum_col = 3 if self._view_mode == "qty" else 5
        if item.column() != price_col:
            return
        r_i = item.row()
        if not (0 <= r_i < len(self._display_rows)):
            return
        new_p = _safe_int(item.text())
        row = self._display_rows[r_i]
        row["unit_price"] = new_p
        row["sum"] = new_p * int(row.get("qty") or 1)
        self._filling_table = True
        try:
            item.setText(str(new_p))
            sum_it = self.tbl.item(r_i, sum_col)
            if sum_it is not None:
                sum_it.setText(format_rub(row["sum"]) if row["sum"] else "—")
        finally:
            self._filling_table = False
        _d1, _d2, period_lbl = self._resolve_period()
        self._update_totals(period_lbl)

    def _update_totals(self, period_lbl: str) -> None:
        total = sum(int(r.get("sum") or 0) for r in self._display_rows)
        c_cnt = sum(1 for r in self._raw_rows if r["section_code"] == "cartridge")
        p_cnt = sum(1 for r in self._raw_rows if r["section_code"] == "printer")
        t_cnt = sum(1 for r in self._raw_rows if r["section_code"] == "typo")
        act_cart_sh = str(self.config.get("active_year") or "2027").strip()
        act_prn_sh = str(self.config.get_printers_active_sheet() or "Принтеры").strip()

        def _is_billable_row(r_item: Dict[str, Any]) -> bool:
            sec = r_item.get("section_code")
            if sec not in ("cartridge", "printer") or r_item.get("billed"):
                return False
            raw = r_item.get("raw_record")
            if not isinstance(raw, dict) or raw.get("is_archive") or int(raw.get("id") or 0) <= 0:
                return False
            sh_nm = str(raw.get("sheet_name") or "").strip()
            if sec == "cartridge":
                return (not act_cart_sh) or (sh_nm == act_cart_sh)
            if str(raw.get("file_id") or "") == "LOCAL_PRINTERS_TEST":
                return True
            return (not act_prn_sh) or (sh_nm == act_prn_sh)

        unb = sum(1 for r in self._raw_rows if _is_billable_row(r))
        self.summary_lbl.setText(
            f"{period_lbl}  •  Всего: {len(self._raw_rows)} "
            f"(Картриджи: {c_cnt}, Техника: {p_cnt}, Типография: {t_cnt})"
        )
        self.total_lbl.setText(f"Итого: {format_rub(total)}")
        self.btn_bill.setEnabled(unb > 0)
        self.btn_bill.setText(f"Выставить счёт ({unb} шт.)" if unb > 0 else "Счета выставлены")

    def _mark_report_items_billed(self) -> None:
        act_cart_sh = str(self.config.get("active_year") or "2027").strip()
        act_prn_sh = str(self.config.get_printers_active_sheet() or "Принтеры").strip()
        cart_targets = [
            r["raw_record"]
            for r in self._raw_rows
            if r["section_code"] == "cartridge"
            and not r.get("billed")
            and isinstance(r.get("raw_record"), dict)
            and not r["raw_record"].get("is_archive")
            and int(r["raw_record"].get("id") or 0) > 0
            and ((not act_cart_sh) or str(r["raw_record"].get("sheet_name") or "").strip() == act_cart_sh)
        ]
        prn_targets = [
            r["raw_record"]
            for r in self._raw_rows
            if r["section_code"] == "printer"
            and not r.get("billed")
            and isinstance(r.get("raw_record"), dict)
            and not r["raw_record"].get("is_archive")
            and int(r["raw_record"].get("id") or 0) > 0
            and (
                str(r["raw_record"].get("file_id") or "") == "LOCAL_PRINTERS_TEST"
                or (not act_prn_sh)
                or str(r["raw_record"].get("sheet_name") or "").strip() == act_prn_sh
            )
        ]
        total_cnt = len(cart_targets) + len(prn_targets)
        if total_cnt == 0:
            return
        ans = QMessageBox.question(
            self,
            "Выставить счёт",
            f"Отметить как оплаченные (зелёным) все позиции из этого отчёта ({total_cnt} шт.)?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        grouped_c: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for rec in cart_targets:
            key = (str(rec.get("file_id") or ""), str(rec.get("file_name") or ""), str(rec.get("sheet_name") or ""))
            grouped_c.setdefault(key, []).append(rec)
        for (fid, fname, sh), recs in grouped_c.items():
            rec_ids = [int(x["id"]) for x in recs if int(x.get("id") or 0) > 0]
            row_nums = [int(x["row_num"]) for x in recs if 2 <= int(x.get("row_num") or 0) < 1_000_000 and not x.get("pending")]
            row_fps_c = {
                str(int(x["row_num"])): {
                    "org": str(x.get("org") or "").strip(),
                    "cartridge": str(x.get("cartridge") or "").strip(),
                    "number": str(x.get("number") or "").strip(),
                    "work": str(x.get("work") or "").strip(),
                    "date_str": normalize_date_str(str(x.get("date_str") or "")),
                }
                for x in recs
                if 2 <= int(x.get("row_num") or 0) < 1_000_000 and not x.get("pending")
            }
            if rec_ids:
                self.cache_db.set_records_billed_local(rec_ids, True)
                if fid:
                    self.cache_db.enqueue_op(
                        op_type="set_billed",
                        file_id=fid,
                        file_name=fname,
                        sheet_name=sh,
                        local_record_id=0,
                        payload={"billed": True, "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps_c},
                    )

        grouped_p: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for rec in prn_targets:
            key = (str(rec.get("file_id") or ""), str(rec.get("file_name") or ""), str(rec.get("sheet_name") or ""))
            grouped_p.setdefault(key, []).append(rec)
        for (fid, fname, sh), recs in grouped_p.items():
            rec_ids = [int(x["id"]) for x in recs if int(x.get("id") or 0) > 0]
            row_nums = [int(x["row_num"]) for x in recs if 2 <= int(x.get("row_num") or 0) < 1_000_000 and not x.get("pending")]
            row_fps_p = {
                str(int(x["row_num"])): {
                    "client": str(x.get("client") or "").strip(),
                    "device": str(x.get("device") or "").strip(),
                    "serial": str(x.get("serial") or "").strip(),
                    "date_str": normalize_date_str(str(x.get("date_str") or "")),
                }
                for x in recs
                if 2 <= int(x.get("row_num") or 0) < 1_000_000 and not x.get("pending")
            }
            if rec_ids:
                self.cache_db.set_printer_records_billed_local(rec_ids, True)
                if fid and fid != "LOCAL_PRINTERS_TEST":
                    self.cache_db.enqueue_op(
                        op_type="set_printer_billed",
                        file_id=fid,
                        file_name=fname,
                        sheet_name=sh,
                        local_record_id=0,
                        payload={"billed": True, "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps_p},
                    )

        self.recalculate()
        self.billed_changed.emit()
        QMessageBox.information(self, "Готово", f"Отмечено счётом позиций: {total_cnt} шт.")

    def _open_print_preview(self) -> None:
        client = self.client_box.text().strip()
        if not client or not self._display_rows:
            QMessageBox.information(self, "Печать", "Нет данных для печати. Выберите клиента и период.")
            return
        _d1, _d2, period_lbl = self._resolve_period()
        org = str(self.config.get("price_print_org", "ЭКСЕЛЕНТ-ПСКОВ") or "ЭКСЕЛЕНТ-ПСКОВ")
        html = build_client_report_html(
            self._display_rows,
            client_name=client,
            period_title=period_lbl,
            org_name=org,
            view_mode=self._view_mode,
            with_prices=self.chk_with_prices.isChecked(),
        )
        safe_cl = re.sub(r'[<>:"/\\|?*]+', "_", client)[:40]
        dlg = _ClientPrintPreviewDialog(html, f"Отчёт_{safe_cl}_{datetime.now().strftime('%Y-%m')}.pdf", parent=self)
        dlg.exec()

    def _export_xlsx(self) -> None:
        client = self.client_box.text().strip()
        if not client or not self._display_rows:
            QMessageBox.information(self, "Excel", "Нет данных для выгрузки. Выберите клиента и период.")
            return
        _d1, _d2, period_lbl = self._resolve_period()
        safe_cl = re.sub(r'[<>:"/\\|?*]+', "_", client)[:40]
        default_name = f"Отчёт_{safe_cl}_{datetime.now().strftime('%Y-%m')}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить отчёт в Excel", default_name, "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            org = str(self.config.get("price_print_org", "ЭКСЕЛЕНТ-ПСКОВ") or "ЭКСЕЛЕНТ-ПСКОВ")
            export_client_report_xlsx(
                path,
                self._display_rows,
                client_name=client,
                period_title=period_lbl,
                org_name=org,
                view_mode=self._view_mode,
                with_prices=self.chk_with_prices.isChecked(),
            )
            QMessageBox.information(self, "Excel сохранён", f"Файл сохранён:\n{path}")
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка выгрузки", f"Не удалось сохранить Excel:\n{exc}")
