import json
import re
from datetime import datetime
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QDate, QMarginsF, Qt, Signal
from PySide6.QtGui import QColor, QPageLayout, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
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


def _norm_client_key(name: str) -> str:
    s = str(name or "").strip()
    if is_individual_client(s):
        return "__fl__"
    return re.sub(r"\s+", " ", s).lower()


def _norm_model_key(name: str) -> str:
    return re.sub(r"[^a-zа-я0-9]+", "", str(name or "").lower())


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


def estimate_cartridge_price(rec: Dict[str, Any], price_items: List[Dict[str, Any]]) -> int:
    """Matches cartridge model & performed works against the unified Price table (refill + repairs_json)."""
    work_low = str(rec.get("work") or "").lower()
    if "списать" in work_low or not price_items:
        return 0
    m_key = _norm_model_key(str(rec.get("cartridge") or ""))
    if not m_key:
        return 0

    matched: Optional[Dict[str, Any]] = None
    for it in price_items:
        cand = _norm_model_key(str(it.get("cartridge") or it.get("model") or it.get("name") or ""))
        if not cand:
            continue
        if cand == m_key:
            matched = it
            break
        if matched is None and (m_key in cand or cand in m_key):
            matched = it

    if not matched:
        return 0

    details: Dict[str, Any] = {}
    if rec.get("details_json"):
        try:
            d = json.loads(rec["details_json"])
            if isinstance(d, dict):
                details = d
        except Exception:
            details = {}

    is_orig = ("оригинал" in work_low) or (str(details.get("ink_type") or "").lower() == "оригинал")
    refill_p = _safe_int(matched.get("refill_orig_price") if is_orig and _safe_int(matched.get("refill_orig_price")) > 0 else matched.get("refill_price"))
    repairs = _parse_repairs_dict(matched.get("repairs_json") or matched.get("repairs"))

    def _rep_price(key: str) -> int:
        entry = repairs.get(key)
        if isinstance(entry, dict):
            if entry.get("enabled", True):
                return _safe_int(entry.get("price"))
        elif isinstance(entry, (int, float, str)):
            return _safe_int(entry)
        return 0

    total = 0
    if "заправ" in work_low or "новый" in work_low or bool(details.get("refill")):
        total += refill_p

    parts_text = work_low + " " + " ".join(str(x).lower() for x in (details.get("parts") or []))
    matched_rep = False

    if "барабан" in parts_text or "фотовал" in parts_text:
        total += _rep_price("drum")
        matched_rep = True
    if "ракел" in parts_text:
        total += _rep_price("blade")
        matched_rep = True
    if "ролик заряда" in parts_text or "вал заряда" in parts_text or "pcr" in parts_text:
        total += _rep_price("pcr")
        matched_rep = True
    if "дозир" in parts_text or "доз." in parts_text:
        total += _rep_price("doctor")
        matched_rep = True
    if "магнит" in parts_text:
        total += _rep_price("mag_roller")
        matched_rep = True
    if "чип" in parts_text or bool(details.get("chip")):
        total += _rep_price("chip")
        matched_rep = True

    if "полный" in parts_text and not matched_rep:
        for rk in ("drum", "blade", "pcr", "doctor", "mag_roller"):
            total += _rep_price(rk)

    if total == 0 and refill_p > 0:
        total = refill_p
    return total


def build_client_report_rows(
    cache_db: CacheDB,
    client_name: str,
    date_from: Tuple[int, int, int],
    date_to: Tuple[int, int, int],
    inc_cart: bool = True,
    inc_prn: bool = True,
    inc_typo: bool = True,
    only_unbilled_cart: bool = False,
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
            price = estimate_cartridge_price(rec, price_items)
            cart = str(rec.get("cartridge") or "").strip()
            work = str(rec.get("work") or "").strip()
            desc = f"{cart} — {work}" if cart and work else (cart or work)
            rows.append(
                {
                    "date_str": normalize_date_str(str(rec.get("date_str") or "")),
                    "sort_key": date_sort_key(str(rec.get("date_str") or "")),
                    "section": "Картриджи",
                    "section_code": "cartridge",
                    "description": desc,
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
            tot, _unk = compute_printer_row_total(str(rec.get("work") or ""), str(rec.get("cost") or ""))
            dev = str(rec.get("device") or "").strip()
            work = str(rec.get("work") or "").strip()
            desc = f"{dev} — {work}" if dev and work else (dev or work)
            ref = str(rec.get("serial") or rec.get("receipt") or "")
            rows.append(
                {
                    "date_str": normalize_date_str(str(rec.get("date_str") or "")),
                    "sort_key": date_sort_key(str(rec.get("date_str") or "")),
                    "section": "Техника",
                    "section_code": "printer",
                    "description": desc,
                    "ref_num": ref,
                    "qty": 1,
                    "unit_price": tot,
                    "sum": tot,
                    "billed": False,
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
            desc = format_order_works_summary(items, max_items=6)
            onum = int(ord_rec.get("order_num") or 0)
            rows.append(
                {
                    "date_str": normalize_date_str(raw_dt),
                    "sort_key": date_sort_key(raw_dt),
                    "section": "Типография",
                    "section_code": "typo",
                    "description": desc,
                    "ref_num": f"Заказ №{onum}" if onum else "",
                    "qty": 1,
                    "unit_price": tot,
                    "sum": tot,
                    "billed": False,
                    "master": str(ord_rec.get("created_by_name") or ""),
                    "raw_record": ord_rec,
                }
            )

    rows.sort(key=lambda r: (r["sort_key"], r["section"], r["description"]))
    return rows


def build_client_report_html(
    rows: List[Dict[str, Any]],
    client_name: str,
    period_title: str,
    org_name: str = "ЭКСЕЛЕНТ-ПСКОВ",
) -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    grand_total = sum(int(r.get("sum") or 0) for r in rows)
    by_sec: Dict[str, Tuple[int, int]] = {}
    tr_list: List[str] = []

    for idx, r in enumerate(rows, start=1):
        sec = str(r.get("section") or "")
        s_cnt, s_sum = by_sec.get(sec, (0, 0))
        by_sec[sec] = (s_cnt + 1, s_sum + int(r.get("sum") or 0))
        bg = "#F7FBF8" if idx % 2 == 0 else "#FFFFFF"
        td = f"padding:5px 7px;border-bottom:1px solid #D5E2DA;font-size:8.6pt;background:{bg};vertical-align:top;"
        p_val = int(r.get("unit_price") or 0)
        s_val = int(r.get("sum") or 0)
        tr_list.append(
            f"<tr>"
            f"<td style='{td}text-align:center;color:#566573;'>{idx}</td>"
            f"<td style='{td}white-space:nowrap;text-align:center;'>{escape(str(r.get('date_str') or ''))}</td>"
            f"<td style='{td}white-space:nowrap;'>{escape(sec)}</td>"
            f"<td style='{td}'>{escape(str(r.get('description') or ''))}</td>"
            f"<td style='{td}white-space:nowrap;font-family:Consolas,monospace;font-size:8.2pt;'>{escape(str(r.get('ref_num') or '—'))}</td>"
            f"<td style='{td}text-align:center;'>{int(r.get('qty') or 1)}</td>"
            f"<td style='{td}text-align:right;white-space:nowrap;'>{format_rub(p_val) if p_val else '—'}</td>"
            f"<td style='{td}text-align:right;white-space:nowrap;font-weight:bold;color:#145A32;'>{format_rub(s_val) if s_val else '—'}</td>"
            f"</tr>"
        )

    sec_summary = " &nbsp;•&nbsp; ".join(
        f"{escape(k)}: <b>{cnt} шт.</b> ({format_rub(sm)})" for k, (cnt, sm) in by_sec.items()
    )

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 8px 10px; }}</style>
</head><body>
  <div style="font-size:13pt;font-weight:bold;color:#145A32;margin-bottom:2px;">{escape(org_name)} — Реестр выполненных работ</div>
  <div style="font-size:9.5pt;margin-bottom:4px;">
    Клиент: <b>{escape(client_name)}</b> &nbsp;•&nbsp; Период: <b>{escape(period_title)}</b>
  </div>
  <div style="font-size:8.3pt;color:#566573;margin-bottom:10px;">
    Позиций: <b>{len(rows)}</b> &nbsp;•&nbsp; {sec_summary} &nbsp;•&nbsp; Сформировано: {today_str}
  </div>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
    <thead>
      <tr>
        <th style="text-align:center;padding:6px 5px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">№</th>
        <th style="text-align:center;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Дата</th>
        <th style="text-align:left;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Раздел</th>
        <th style="text-align:left;padding:6px 7px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Модель / выполненные работы</th>
        <th style="text-align:left;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">№ / S/n</th>
        <th style="text-align:center;padding:6px 5px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Кол-во</th>
        <th style="text-align:right;padding:6px 6px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Цена</th>
        <th style="text-align:right;padding:6px 7px;font-size:8.3pt;background:#145A32;color:#FFFFFF;">Сумма</th>
      </tr>
    </thead>
    <tbody>
      {"".join(tr_list)}
      <tr>
        <td colspan="7" style="padding:8px 8px;text-align:right;font-size:10pt;font-weight:bold;background:#EAFAF1;border-top:2px solid #145A32;">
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

    headers = ["№", "Дата", "Раздел", "Модель / выполненные работы", "№ / S/n", "Кол-во", "Цена, ₽", "Сумма, ₽"]
    hdr_fill = PatternFill("solid", fgColor="145A32")
    hdr_font = Font(name="Segoe UI", size=9.5, bold=True, color="FFFFFF")
    zebra_fill = PatternFill("solid", fgColor="F5FAF7")
    thin = Side(style="thin", color="CFDAD2")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    start_row = 4
    ws.row_dimensions[start_row].height = 24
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
        vals = [
            idx,
            str(r.get("date_str") or ""),
            str(r.get("section") or ""),
            str(r.get("description") or ""),
            str(r.get("ref_num") or ""),
            qty,
            price,
            f"=F{rr}*G{rr}",
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=rr, column=c_idx, value=val)
            cell.font = Font(name="Segoe UI", size=9.5)
            cell.border = border
            if idx % 2 == 0:
                cell.fill = zebra_fill
            if c_idx in (1, 2, 6):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c_idx in (7, 8):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "#,##0"
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    tot_row = start_row + len(rows) + 1
    ws.row_dimensions[tot_row].height = 24
    ws.cell(row=tot_row, column=7, value="ИТОГО:").font = Font(name="Segoe UI", size=10, bold=True)
    ws.cell(row=tot_row, column=7).alignment = Alignment(horizontal="right", vertical="center")
    tot_cell = ws.cell(
        row=tot_row,
        column=8,
        value=f"=SUM(H{start_row + 1}:H{tot_row - 1})" if rows else 0,
    )
    tot_cell.font = Font(name="Segoe UI", size=10.5, bold=True, color="145A32")
    tot_cell.fill = PatternFill("solid", fgColor="EAFAF1")
    tot_cell.number_format = "#,##0"
    tot_cell.alignment = Alignment(horizontal="right", vertical="center")
    tot_cell.border = border

    ws.freeze_panes = "A5"
    widths = (6, 13, 14, 48, 16, 9, 13, 14)
    for c_idx, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c_idx)].width = w

    wb.save(path)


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
    """Monthly / custom-period statement by client across Cartridges, Printers, and Typography."""

    billed_changed = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._rows: List[Dict[str, Any]] = []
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
        self.client_box.setMinimumWidth(220)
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
        r2.setSpacing(12)
        self.chk_cart = QCheckBox("Картриджи")
        self.chk_cart.setChecked(True)
        self.chk_prn = QCheckBox("Техника / Принтеры")
        self.chk_prn.setChecked(True)
        self.chk_typo = QCheckBox("Типография")
        self.chk_typo.setChecked(True)
        self.chk_unbilled = QCheckBox("Только картриджи без счёта")
        self.chk_unbilled.setChecked(False)

        for cb in (self.chk_cart, self.chk_prn, self.chk_typo, self.chk_unbilled):
            cb.toggled.connect(lambda _c=False: self.recalculate())
            r2.addWidget(cb)

        r2.addStretch(1)

        self.btn_bill = QPushButton("Выставить счёт")
        self.btn_bill.setFixedHeight(28)
        self.btn_bill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bill.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; border-radius: 5px; padding: 0px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #D4EFDF; }"
            "QPushButton:disabled { background: #F4F6F7; color: #95A5A6; border-color: #D5DBDB; }"
        )
        self.btn_bill.clicked.connect(lambda _=False: self._mark_report_cartridges_billed())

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

        hint = QLabel("Цены по картриджам подставляются из Прайса. Любую цену в столбце «Цена (₽)» можно поправить двойным кликом перед печатью или выгрузкой.")
        hint.setStyleSheet("color: #5D7366; font-size: 8.6pt; background: transparent;")
        tl.addWidget(hint)

        self.tbl = QTableWidget(0, 8)
        self.tbl.setHorizontalHeaderLabels(
            ["Дата", "Раздел", "Модель / выполненные работы", "№ / S/n", "Кол-во", "Цена (₽)", "Сумма (₽)", "Счёт"]
        )
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.itemChanged.connect(self._on_table_item_changed)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        for c, w in ((0, 92), (1, 96), (3, 108), (4, 60), (5, 92), (6, 98), (7, 84)):
            self.tbl.setColumnWidth(c, w)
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

    def recalculate(self) -> None:
        client = self.client_box.text().strip()
        d1, d2, period_lbl = self._resolve_period()
        if not client:
            self._rows = []
            self._render_table()
            self.summary_lbl.setText("Выберите клиента для формирования реестра работ.")
            self.total_lbl.setText("Итого: 0 ₽")
            self.btn_bill.setEnabled(False)
            self.btn_bill.setText("Выставить счёт")
            return

        self._rows = build_client_report_rows(
            self.cache_db,
            client_name=client,
            date_from=d1,
            date_to=d2,
            inc_cart=self.chk_cart.isChecked(),
            inc_prn=self.chk_prn.isChecked(),
            inc_typo=self.chk_typo.isChecked(),
            only_unbilled_cart=self.chk_unbilled.isChecked(),
        )
        self._render_table()
        self._update_totals(period_lbl)

    def _render_table(self) -> None:
        self._filling_table = True
        try:
            self.tbl.setRowCount(len(self._rows))
            _if = getattr(Qt, "ItemFlag", Qt)
            ro_flags = _if.ItemIsEnabled | _if.ItemIsSelectable
            ed_flags = ro_flags | _if.ItemIsEditable
            for r_i, row in enumerate(self._rows):
                vals = [
                    str(row["date_str"]),
                    str(row["section"]),
                    str(row["description"]),
                    str(row["ref_num"] or "—"),
                    str(row["qty"]),
                    str(int(row["unit_price"] or 0)),
                    format_rub(int(row["sum"] or 0)) if int(row["sum"] or 0) else "—",
                    "Выставлен" if row.get("billed") else ("—" if row["section_code"] != "cartridge" else "Нет"),
                ]
                for c_i, val in enumerate(vals):
                    it = QTableWidgetItem(val)
                    it.setFlags(ed_flags if c_i == 5 else ro_flags)
                    if c_i in (0, 4, 7):
                        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    elif c_i in (5, 6):
                        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if c_i == 6:
                        f = it.font()
                        f.setBold(True)
                        it.setFont(f)
                        it.setForeground(QColor("#145A32"))
                    elif c_i == 7 and row.get("billed"):
                        it.setBackground(QColor("#92D050"))
                        it.setForeground(QColor("#145A32"))
                    self.tbl.setItem(r_i, c_i, it)
        finally:
            self._filling_table = False

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._filling_table or item.column() != 5:
            return
        r_i = item.row()
        if not (0 <= r_i < len(self._rows)):
            return
        new_p = _safe_int(item.text())
        self._rows[r_i]["unit_price"] = new_p
        self._rows[r_i]["sum"] = new_p * int(self._rows[r_i].get("qty") or 1)
        self._filling_table = True
        try:
            item.setText(str(new_p))
            sum_it = self.tbl.item(r_i, 6)
            if sum_it is not None:
                sum_it.setText(format_rub(self._rows[r_i]["sum"]) if self._rows[r_i]["sum"] else "—")
        finally:
            self._filling_table = False
        _d1, _d2, period_lbl = self._resolve_period()
        self._update_totals(period_lbl)

    def _update_totals(self, period_lbl: str) -> None:
        total = sum(int(r.get("sum") or 0) for r in self._rows)
        c_cnt = sum(1 for r in self._rows if r["section_code"] == "cartridge")
        p_cnt = sum(1 for r in self._rows if r["section_code"] == "printer")
        t_cnt = sum(1 for r in self._rows if r["section_code"] == "typo")
        unb = sum(
            1
            for r in self._rows
            if r["section_code"] == "cartridge"
            and not r.get("billed")
            and not (r.get("raw_record") or {}).get("is_archive")
            and int((r.get("raw_record") or {}).get("id") or 0) > 0
        )
        self.summary_lbl.setText(
            f"{period_lbl}  •  Позиций: {len(self._rows)} "
            f"(Картриджи: {c_cnt}, Техника: {p_cnt}, Типография: {t_cnt})"
        )
        self.total_lbl.setText(f"Итого: {format_rub(total)}")
        self.btn_bill.setEnabled(unb > 0)
        self.btn_bill.setText(f"Выставить счёт ({unb} шт.)" if unb > 0 else "Счета выставлены")

    def _mark_report_cartridges_billed(self) -> None:
        targets = [
            r["raw_record"]
            for r in self._rows
            if r["section_code"] == "cartridge"
            and not r.get("billed")
            and isinstance(r.get("raw_record"), dict)
            and not r["raw_record"].get("is_archive")
            and int(r["raw_record"].get("id") or 0) > 0
        ]
        if not targets:
            return
        ans = QMessageBox.question(
            self,
            "Выставить счёт",
            f"Отметить как оплаченные (зелёным) все картриджи из этого отчёта ({len(targets)} шт.)?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for rec in targets:
            key = (
                str(rec.get("file_id") or ""),
                str(rec.get("file_name") or ""),
                str(rec.get("sheet_name") or ""),
            )
            grouped.setdefault(key, []).append(rec)

        for (fid, fname, sh), recs in grouped.items():
            rec_ids = [int(x["id"]) for x in recs if int(x.get("id") or 0) > 0]
            row_nums = [int(x["row_num"]) for x in recs if int(x.get("row_num") or 0) >= 2 and not x.get("pending")]
            if rec_ids:
                self.cache_db.set_records_billed_local(rec_ids, True)
                if fid:
                    self.cache_db.enqueue_op(
                        op_type="set_billed",
                        file_id=fid,
                        file_name=fname,
                        sheet_name=sh,
                        local_record_id=0,
                        payload={"billed": True, "record_ids": rec_ids, "row_nums": row_nums},
                    )

        self.recalculate()
        self.billed_changed.emit()
        QMessageBox.information(self, "Готово", f"Отмечено счётом картриджей: {len(targets)} шт.")

    def _open_print_preview(self) -> None:
        client = self.client_box.text().strip()
        if not client or not self._rows:
            QMessageBox.information(self, "Печать", "Нет данных для печати. Выберите клиента и период.")
            return
        _d1, _d2, period_lbl = self._resolve_period()
        org = str(self.config.get("price_print_org", "ЭКСЕЛЕНТ-ПСКОВ") or "ЭКСЕЛЕНТ-ПСКОВ")
        html = build_client_report_html(self._rows, client_name=client, period_title=period_lbl, org_name=org)
        safe_cl = re.sub(r'[<>:"/\\|?*]+', "_", client)[:40]
        dlg = _ClientPrintPreviewDialog(html, f"Отчёт_{safe_cl}_{datetime.now().strftime('%Y-%m')}.pdf", parent=self)
        dlg.exec()

    def _export_xlsx(self) -> None:
        client = self.client_box.text().strip()
        if not client or not self._rows:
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
            export_client_report_xlsx(path, self._rows, client_name=client, period_title=period_lbl, org_name=org)
            QMessageBox.information(self, "Excel сохранён", f"Файл сохранён:\n{path}")
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка выгрузки", f"Не удалось сохранить Excel:\n{exc}")
