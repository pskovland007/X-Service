from datetime import date, datetime
from html import escape
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QDate, QMarginsF, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QPageLayout, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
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
from app.date_utils import normalize_date_str
from app.paths import get_app_dir
from app.themes import get_theme_palette
from app.widgets import (
    FL_DISPLAY,
    LiveSearchBox,
    UnifiedDatePicker,
    UnifiedSelectBox,
    parse_flexible_date,
)

LOCAL_TEMPLATE_META: Dict[str, Dict[str, Any]] = {
    "custom": {
        "label": "Свой журнал (авто-шапка)",
        "default_sheet": "Журнал",
        "default_headers": ["Дата", "Клиент", "Описание / Работа", "Мастер", "Сумма", "Примечание"],
    },
    "cartridges": {
        "label": "Картриджи (локальный Excel)",
        "default_sheet": "Картриджи",
        "default_headers": ["Организация", "Картридж", "№", "Вып. работа", "Сотрудник", "Дата"],
    },
    "printers": {
        "label": "Принтеры и техника (локальный Excel)",
        "default_sheet": "Принтеры",
        "default_headers": [
            "Клиент", "Квитанция", "Принтер-Копир", "S/n", "Счётчик",
            "Вып. работа", "Дата", "Мастер", "Стоимость", "Комментарий",
        ],
    },
    "price": {
        "label": "Прайс-лист (локальный Excel)",
        "default_sheet": "Прайс",
        "default_headers": ["Категория", "Бренд", "Позиция / Модель", "Цена", "Примечание"],
    },
}


def resolve_local_excel_path(raw_path: str) -> Path:
    text = str(raw_path or "").strip()
    p = Path(text)
    if not p.is_absolute():
        p = get_app_dir() / p
    return p


def detect_column_kind(header_name: str, template: str = "custom") -> str:
    """
    Inspects an Excel column title and returns the best smart input control kind:
      'date' | 'client' | 'cartridge' | 'device' | 'master' | 'money' | 'text'
    """
    h = str(header_name or "").strip().lower()
    if not h:
        return "text"
    if any(k in h for k in ("дата", "date", "срок")):
        return "date"
    if any(k in h for k in ("клиент", "организ", "фирм", "заказчик", "контрагент")):
        return "client"
    if "картридж" in h:
        return "cartridge"
    if any(k in h for k in ("принтер", "техник", "аппарат", "устройств", "копир")):
        return "device"
    if "модел" in h:
        return "cartridge" if template == "cartridges" else ("device" if template == "printers" else "text")
    if any(k in h for k in ("мастер", "сотрудник", "исполнител", "инженер")):
        return "master"
    if any(k in h for k in ("цена", "стоимост", "сумм", "итого", "оплат", "руб", "₽")):
        return "money"
    return "text"


def parse_money_amount(raw: Any) -> int:
    s = str(raw or "").strip()
    if not s:
        return 0
    total = 0
    for part in s.replace(",", ".").split("+"):
        m = re.search(r"\d+(?:\.\d+)?", part)
        if m:
            try:
                total += int(round(float(m.group(0))))
            except ValueError:
                pass
    return total


def _cell_to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (datetime, date)):
        return val.strftime("%d.%m.%Y")
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _atomic_save_workbook(wb: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.stem}.{os.getpid()}.tmp.xlsx")
    try:
        wb.save(str(tmp_path))
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
        raise


def create_local_excel_workbook(
    path: Path,
    template: str = "custom",
    custom_headers: Optional[List[str]] = None,
    sheet_name: str = "",
) -> Path:
    """Creates a clean, styled .xlsx workbook ready for LocalExcelTab."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    meta = LOCAL_TEMPLATE_META.get(template, LOCAL_TEMPLATE_META["custom"])
    headers = [str(h).strip() for h in (custom_headers or []) if str(h).strip()]
    if not headers:
        headers = list(meta["default_headers"])
    sname = str(sheet_name or meta["default_sheet"]).strip() or "Журнал"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sname[:31]

    hdr_fill = PatternFill(start_color="145A32", end_color="145A32", fill_type="solid")
    hdr_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")

    for c_i, h_title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c_i, value=h_title)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        col_letter = openpyxl.utils.get_column_letter(c_i)
        ws.column_dimensions[col_letter].width = max(14, min(32, len(h_title) + 6))

    ws.freeze_panes = "A2"
    _atomic_save_workbook(wb, path)
    wb.close()
    return path


def read_local_excel_sheet(
    path: Path,
    sheet_name: str = "",
    template: str = "custom",
) -> Tuple[List[str], str, List[str], List[Tuple[int, List[str]]]]:
    """
    Reads an Excel workbook safely without modifying it.
    Returns: (all_sheet_names, active_sheet_name, headers, rows=[(excel_row_num, [cell_str, ...])])
    """
    import openpyxl

    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    try:
        sheet_names = [str(s) for s in wb.sheetnames]
        if not sheet_names:
            return [], "", [], []
        active_sn = sheet_name if sheet_name in sheet_names else sheet_names[0]
        ws = wb[active_sn]

        headers: List[str] = []
        header_row_num = 0
        rows: List[Tuple[int, List[str]]] = []

        for r_idx, raw_row in enumerate(ws.iter_rows(values_only=True), start=1):
            vals = [_cell_to_str(v) for v in (raw_row or ())]
            # Trim trailing empty cells
            while vals and vals[-1] == "":
                vals.pop()
            if not vals:
                continue

            if not headers:
                headers = [v if v else f"Колонка {i + 1}" for i, v in enumerate(vals)]
                header_row_num = r_idx
                continue

            if len(vals) > len(headers):
                for extra_i in range(len(headers), len(vals)):
                    headers.append(f"Колонка {extra_i + 1}")
            rows.append((r_idx, vals))

        if not headers:
            meta = LOCAL_TEMPLATE_META.get(template, LOCAL_TEMPLATE_META["custom"])
            headers = list(meta["default_headers"])

        # Pad every data row to len(headers)
        col_n = len(headers)
        norm_rows: List[Tuple[int, List[str]]] = []
        for r_idx, vals in rows:
            padded = list(vals) + [""] * max(0, col_n - len(vals))
            norm_rows.append((r_idx, padded[:col_n]))

        return sheet_names, active_sn, headers, norm_rows
    finally:
        wb.close()


def append_local_excel_row(
    path: Path,
    sheet_name: str,
    headers: List[str],
    row_values: List[str],
) -> int:
    import openpyxl

    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
        # Ensure header row exists if sheet was totally blank
        if ws.max_row == 1 and all(ws.cell(1, c).value in (None, "") for c in range(1, max(2, len(headers) + 1))):
            for c_i, h in enumerate(headers, start=1):
                ws.cell(1, c_i, h)
        target_row = ws.max_row + 1
        while target_row > 2 and all(ws.cell(target_row - 1, c).value in (None, "") for c in range(1, max(2, len(headers) + 1))):
            target_row -= 1
        for c_i, val in enumerate(row_values, start=1):
            ws.cell(target_row, c_i, val)
        _atomic_save_workbook(wb, path)
        return target_row
    finally:
        wb.close()


def update_local_excel_row(
    path: Path,
    sheet_name: str,
    excel_row_num: int,
    row_values: List[str],
) -> None:
    import openpyxl

    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
        for c_i, val in enumerate(row_values, start=1):
            ws.cell(int(excel_row_num), c_i, val)
        _atomic_save_workbook(wb, path)
    finally:
        wb.close()


def delete_local_excel_rows(
    path: Path,
    sheet_name: str,
    excel_row_nums: List[int],
) -> None:
    import openpyxl

    valid = sorted({int(r) for r in excel_row_nums if int(r) >= 2}, reverse=True)
    if not valid:
        return
    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.active
        for r_num in valid:
            if 2 <= r_num <= ws.max_row:
                ws.delete_rows(r_num, 1)
        _atomic_save_workbook(wb, path)
    finally:
        wb.close()


def _create_smart_field_widget(
    header_name: str,
    kind: str,
    cache_db: CacheDB,
    config: AppConfig,
    palette_cfg: Dict[str, str],
    initial_value: str = "",
) -> QWidget:
    acc = palette_cfg.get("accent", "#198744")
    hdr = palette_cfg.get("header", "#145A32")
    sel = palette_cfg.get("selection", "#D4EFDF")

    if kind == "date":
        qd = parse_flexible_date(initial_value) if initial_value else QDate.currentDate()
        w = UnifiedDatePicker(initial_date=qd, header_hex=hdr, accent_hex=acc, sel_hex=sel)
        return w
    if kind == "client":
        w = LiveSearchBox(
            placeholder=header_name,
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        try:
            w.set_items(cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        except Exception:
            pass
        if initial_value:
            w.setText(FL_DISPLAY if is_individual_client(initial_value) else initial_value)
        return w
    if kind == "cartridge":
        w = LiveSearchBox(placeholder=header_name, select_all_on_focus=True)
        try:
            models = [m for m, _ink in cache_db.get_all_models(by_frequency=True)]
            w.set_items(models, keep_text=False)
        except Exception:
            pass
        if initial_value:
            w.setText(initial_value)
        return w
    if kind == "device":
        w = LiveSearchBox(placeholder=header_name, select_all_on_focus=True)
        try:
            w.set_items(cache_db.get_all_devices(by_frequency=True), keep_text=False)
        except Exception:
            pass
        if initial_value:
            w.setText(initial_value)
        return w
    if kind == "master":
        w = UnifiedSelectBox(min_width=112, accent_hex=acc)
        masters = list(config.get("masters") or ["Костя", "Дэн"])
        w.addItems(masters)
        target_m = initial_value or str(config.get("current_master") or "")
        if target_m:
            idx = w.findText(target_m)
            if idx >= 0:
                w.setCurrentIndex(idx)
            else:
                w.addItem(target_m, target_m)
                w.setCurrentIndex(w.count() - 1)
        return w

    w = QLineEdit(str(initial_value or ""))
    w.setFixedHeight(28)
    w.setPlaceholderText(f"{header_name} (₽)..." if kind == "money" else f"{header_name}...")
    return w


def _read_smart_field_value(widget: QWidget, kind: str) -> str:
    if isinstance(widget, UnifiedDatePicker):
        return widget.date().toString("dd.MM.yyyy")
    if isinstance(widget, LiveSearchBox):
        txt = widget.text().strip()
        if kind == "client" and is_individual_client(txt):
            return FL_DISPLAY
        return txt
    if isinstance(widget, UnifiedSelectBox):
        return widget.currentText().strip()
    if isinstance(widget, QLineEdit):
        return widget.text().strip()
    return ""


def _reset_smart_field_value(widget: QWidget, kind: str, config: AppConfig) -> None:
    if isinstance(widget, UnifiedDatePicker):
        widget.setDate(QDate.currentDate())
    elif isinstance(widget, LiveSearchBox):
        if kind != "client":
            widget.clear()
    elif isinstance(widget, UnifiedSelectBox):
        cur_m = str(config.get("current_master") or "")
        if cur_m:
            idx = widget.findText(cur_m)
            if idx >= 0:
                widget.setCurrentIndex(idx)
    elif isinstance(widget, QLineEdit):
        widget.clear()


class _LocalRowEditDialog(QDialog):
    """Dynamic edit dialog built automatically from the Excel sheet's Row-1 headers."""

    def __init__(
        self,
        headers: List[str],
        kinds: List[str],
        values: List[str],
        cache_db: CacheDB,
        config: AppConfig,
        palette_cfg: Dict[str, str],
        row_num: int,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Редактировать строку #{row_num}")
        self.setMinimumWidth(500)
        self._kinds = list(kinds)
        self._widgets: List[QWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)
        form.setSpacing(8)

        for idx, h in enumerate(headers):
            val = values[idx] if idx < len(values) else ""
            w = _create_smart_field_widget(h, kinds[idx], cache_db, config, palette_cfg, initial_value=val)
            self._widgets.append(w)
            form.addRow(f"{h}:", w)
        root.addWidget(card)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.clicked.connect(self.reject)
        b_save = QPushButton("Сохранить")
        b_save.setObjectName("PrimaryBtn")
        b_save.clicked.connect(self.accept)
        btns.addWidget(b_cancel)
        btns.addWidget(b_save)
        root.addLayout(btns)

    def result_values(self) -> List[str]:
        return [_read_smart_field_value(w, k) for w, k in zip(self._widgets, self._kinds)]


class _LocalPrintDialog(QDialog):
    def __init__(self, title: str, headers: List[str], rows: List[List[str]], money_cols: List[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Печать — {title}")
        self.resize(900, 640)
        today_s = datetime.now().strftime("%d.%m.%Y %H:%M")

        ths = "".join(
            f"<th style='background:#145A32;color:#FFFFFF;padding:5px 7px;text-align:left;font-size:8.4pt;'>{escape(h)}</th>"
            for h in headers
        )
        trs = []
        money_totals: Dict[int, int] = {c: 0 for c in money_cols}
        for i, r in enumerate(rows):
            bg = "#F7FAF8" if i % 2 == 1 else "#FFFFFF"
            tds = []
            for c_i in range(len(headers)):
                v = r[c_i] if c_i < len(r) else ""
                if c_i in money_totals:
                    money_totals[c_i] += parse_money_amount(v)
                align = "right" if c_i in money_cols else "left"
                tds.append(
                    f"<td style='padding:4px 7px;border-bottom:1px solid #D5E2DA;background:{bg};"
                    f"text-align:{align};font-size:8.5pt;'>{escape(v)}</td>"
                )
            trs.append("<tr>" + "".join(tds) + "</tr>")

        sum_note = ""
        if money_totals:
            parts = [f"{escape(headers[c])}: <b>{tot:,} ₽</b>".replace(",", " ") for c, tot in money_totals.items() if tot > 0]
            if parts:
                sum_note = " &nbsp;•&nbsp; " + " &nbsp;•&nbsp; ".join(parts)

        self._html = (
            f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<style>body{{font-family:'Segoe UI',Arial,sans-serif;color:#1C2833;}}</style></head><body>"
            f"<div style='font-size:12.5pt;font-weight:bold;color:#145A32;'>{escape(title)}</div>"
            f"<div style='font-size:8.5pt;color:#566573;margin:2px 0 8px 0;'>"
            f"Строк: <b>{len(rows)}</b>{sum_note} &nbsp;•&nbsp; {today_s}</div>"
            f"<table width='100%' cellspacing='0' cellpadding='0' style='border-collapse:collapse;'>"
            f"<thead><tr>{ths}</tr></thead><tbody>{''.join(trs)}</tbody></table></body></html>"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)
        br = QTextBrowser()
        br.setHtml(self._html)
        root.addWidget(br, 1)

        btns = QHBoxLayout()
        b_pdf = QPushButton("Сохранить в PDF...")
        b_pdf.clicked.connect(self._save_pdf)
        b_prn = QPushButton("Печать...")
        b_prn.setObjectName("PrimaryBtn")
        b_prn.clicked.connect(self._print_now)
        b_cls = QPushButton("Закрыть")
        b_cls.clicked.connect(self.reject)
        btns.addWidget(b_pdf)
        btns.addWidget(b_prn)
        btns.addStretch(1)
        btns.addWidget(b_cls)
        root.addLayout(btns)

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        try:
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
            printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Unit.Millimeter)
        except Exception:
            pass
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)
            self.accept()

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить в PDF", "Локальный_журнал.pdf", "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        try:
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
            printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Unit.Millimeter)
        except Exception:
            pass
        doc = QTextDocument()
        doc.setHtml(self._html)
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Файл сохранён:\n{path}")


class LocalExcelTab(QWidget):
    """
    Universal local .xlsx workspace tab (Block 2 — Variant 1):
    - Dynamically builds the top entry bar directly from Row 1 of the active Excel sheet!
    - Smart field auto-detection: Date -> Calendar, Client -> Org LiveSearch, Cartridge/Device -> LiveSearch,
      Master -> Masters dropdown, Price/Sum -> auto-calculated total!
    - Atomic direct saves straight back into the local .xlsx file on disk.
    """

    status_message = Signal(str)
    selection_summary_changed = Signal(int, int)

    def __init__(
        self,
        local_cfg: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.local_cfg = dict(local_cfg)
        self.config = config
        self.cache_db = cache_db
        self.template: str = str(local_cfg.get("template") or "custom").strip() or "custom"
        self.palette_cfg = get_theme_palette(
            local_cfg.get("theme", "mint"),
            local_cfg.get("custom_color", ""),
        )
        self._sheet_names: List[str] = []
        self._active_sheet: str = ""
        self._headers: List[str] = []
        self._col_kinds: List[str] = []
        self._money_cols: List[int] = []
        self._all_rows: List[Tuple[int, List[str]]] = []
        self._visible_rows: List[Tuple[int, List[str]]] = []
        self._form_widgets: List[QWidget] = []

        self._build_ui()
        self._apply_pastel_theme()
        self.reload_from_excel(scroll_to_bottom=True)

    def file_path(self) -> Path:
        return resolve_local_excel_path(str(self.local_cfg.get("file_path") or ""))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(7)

        # ---- Dynamic Auto-Header Form Card ----
        self.form_card = QFrame()
        self.form_card.setObjectName("LocalFormCard")
        fc_lay = QVBoxLayout(self.form_card)
        fc_lay.setContentsMargins(12, 9, 12, 9)
        fc_lay.setSpacing(7)

        self.fields_host = QWidget()
        self.fields_host.setObjectName("LocalFieldsHost")
        self.fields_host.setStyleSheet("QWidget#LocalFieldsHost { background: transparent; }")
        self.fields_grid = QGridLayout(self.fields_host)
        self.fields_grid.setContentsMargins(0, 0, 0, 0)
        self.fields_grid.setHorizontalSpacing(8)
        self.fields_grid.setVerticalSpacing(6)
        fc_lay.addWidget(self.fields_host)

        act_row = QHBoxLayout()
        act_row.setContentsMargins(0, 2, 0, 0)
        act_row.setSpacing(8)
        tpl_lbl = LOCAL_TEMPLATE_META.get(self.template, LOCAL_TEMPLATE_META["custom"])["label"]
        self.file_badge_lbl = QLabel(f"Локальный Excel ({tpl_lbl}) · {self.file_path().name}")
        self.file_badge_lbl.setStyleSheet("QLabel { color: #566573; font-size: 8.5pt; background: transparent; border: none; }")
        self.btn_add_row = QPushButton("+ Добавить строку")
        self.btn_add_row.setObjectName("TabPrimaryBtn")
        self.btn_add_row.setFixedHeight(28)
        self.btn_add_row.setMinimumWidth(138)
        self.btn_add_row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_row.clicked.connect(self._add_row_now)
        act_row.addWidget(self.file_badge_lbl, 1)
        act_row.addWidget(self.btn_add_row)
        fc_lay.addLayout(act_row)

        root.addWidget(self.form_card)

        # ---- Toolbar ----
        tb = QHBoxLayout()
        tb.setSpacing(6)

        tb.addWidget(QLabel("Лист:"))
        self.sheet_combo = UnifiedSelectBox(min_width=106, accent_hex=self.palette_cfg["accent"])
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)
        tb.addWidget(self.sheet_combo)

        self.filter_edit = QLineEdit()
        self.filter_edit.setFixedHeight(28)
        self.filter_edit.setPlaceholderText("Поиск по всем столбцам листа...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        tb.addWidget(self.filter_edit, 1)

        self.sum_badge = QLabel("")
        self.sum_badge.setVisible(False)
        self.sum_badge.setStyleSheet(
            "QLabel { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 5px; padding: 2px 9px; font-weight: 700; font-size: 8.8pt; }"
        )
        tb.addWidget(self.sum_badge)

        btn_edit = QPushButton("Изменить")
        btn_edit.setFixedHeight(28)
        btn_edit.clicked.connect(self._edit_selected_row)

        btn_del = QPushButton("Удалить")
        btn_del.setFixedHeight(28)
        btn_del.clicked.connect(self._delete_selected_rows)

        btn_print = QPushButton("Печать / PDF")
        btn_print.setFixedHeight(28)
        btn_print.clicked.connect(self._open_print)

        btn_excel = QPushButton("Открыть в Excel")
        btn_excel.setFixedHeight(28)
        btn_excel.clicked.connect(self._open_in_excel)

        btn_reload = QPushButton("Обновить")
        btn_reload.setFixedHeight(28)
        btn_reload.setToolTip("Перечитать файл Excel с диска")
        btn_reload.clicked.connect(lambda: self.reload_from_excel(scroll_to_bottom=False))

        tb.addWidget(btn_edit)
        tb.addWidget(btn_del)
        tb.addWidget(btn_print)
        tb.addWidget(btn_excel)
        tb.addWidget(btn_reload)
        root.addLayout(tb)

        # ---- Table ----
        self.table = QTableWidget(0, 0)
        self.table.setObjectName("LocalExcelTable")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.doubleClicked.connect(lambda _idx: self._edit_selected_row())
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        root.addWidget(self.table, 1)

    def _apply_pastel_theme(self) -> None:
        p = self.palette_cfg
        self.setStyleSheet(
            f"""
            LocalExcelTab {{
                background-color: {p['bg']};
            }}
            QFrame#LocalFormCard {{
                background-color: {p['card']};
                border: 1.5px solid {p['border']};
                border-radius: 8px;
            }}
            QPushButton#TabPrimaryBtn {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border: 1px solid {p['header']};
                font-weight: 600;
            }}
            QPushButton#TabPrimaryBtn:hover {{
                background-color: {p['accent_hover']};
            }}
            QTableWidget#LocalExcelTable {{
                background-color: #FFFFFF;
                alternate-background-color: {p['card']};
                border: 1px solid {p['border']};
                border-radius: 6px;
                gridline-color: #E3EAE6;
                selection-background-color: {p['selection']};
                selection-color: {p['selection_text']};
                outline: 0;
            }}
            QTableWidget#LocalExcelTable::item {{
                padding: 3px 8px;
                border: none;
            }}
            QTableWidget#LocalExcelTable QHeaderView::section {{
                background-color: {p['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {p['header_sep']};
            }}
            QTableWidget#LocalExcelTable QHeaderView::section:last {{
                border-right: none;
            }}
            """
        )

    def _rebuild_dynamic_form(self) -> None:
        while self.fields_grid.count():
            it = self.fields_grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._form_widgets.clear()

        if not self._headers:
            return

        # Clean multi-column layout: up to 4 fields per row so wide sheets wrap neatly into 2-3 compact rows
        cols_per_row = min(4, max(2, len(self._headers)))
        if len(self._headers) >= 7:
            cols_per_row = 5
        for c in range(cols_per_row):
            self.fields_grid.setColumnStretch(c, 1)

        for idx, (h_title, kind) in enumerate(zip(self._headers, self._col_kinds)):
            r_i = idx // cols_per_row
            c_i = idx % cols_per_row

            cell_box = QWidget()
            cell_box.setObjectName("LocalFieldCell")
            cell_box.setStyleSheet("QWidget#LocalFieldCell { background: transparent; }")
            cl = QVBoxLayout(cell_box)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(2)

            lbl = QLabel(h_title)
            lbl.setStyleSheet("QLabel { font-size: 8.2pt; font-weight: 600; color: #34495E; background: transparent; border: none; }")
            inp = _create_smart_field_widget(h_title, kind, self.cache_db, self.config, self.palette_cfg)
            if isinstance(inp, QLineEdit):
                inp.returnPressed.connect(self._add_row_now)
            self._form_widgets.append(inp)
            cl.addWidget(lbl)
            cl.addWidget(inp)
            self.fields_grid.addWidget(cell_box, r_i, c_i)

    def reload_from_excel(self, scroll_to_bottom: bool = False) -> None:
        fpath = self.file_path()
        if not fpath.exists():
            self.file_badge_lbl.setText(f"Файл не найден: {fpath}")
            self.file_badge_lbl.setStyleSheet("QLabel { color: #922B21; font-weight: 700; font-size: 8.6pt; background: transparent; border: none; }")
            self.btn_add_row.setEnabled(False)
            self.table.setRowCount(0)
            return

        try:
            sheets, active_sn, headers, rows = read_local_excel_sheet(
                fpath, sheet_name=self._active_sheet, template=self.template
            )
        except Exception as exc:
            self.file_badge_lbl.setText(f"Ошибка чтения Excel ({fpath.name}): {exc}")
            self.file_badge_lbl.setStyleSheet("QLabel { color: #922B21; font-size: 8.5pt; background: transparent; border: none; }")
            self.btn_add_row.setEnabled(False)
            return

        self.btn_add_row.setEnabled(True)
        tpl_lbl = LOCAL_TEMPLATE_META.get(self.template, LOCAL_TEMPLATE_META["custom"])["label"]
        self.file_badge_lbl.setText(f"Локальный Excel ({tpl_lbl}) · {fpath.name} · строк: {len(rows)}")
        self.file_badge_lbl.setStyleSheet("QLabel { color: #566573; font-size: 8.5pt; background: transparent; border: none; }")

        self._sheet_names = sheets
        self._active_sheet = active_sn
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        idx = self.sheet_combo.findText(active_sn)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)

        headers_changed = (headers != self._headers)
        self._headers = headers
        self._col_kinds = [detect_column_kind(h, self.template) for h in headers]
        self._money_cols = [i for i, k in enumerate(self._col_kinds) if k == "money"]
        self._all_rows = rows

        if headers_changed or not self._form_widgets:
            self._rebuild_dynamic_form()

        self._apply_filter(scroll_to_bottom=scroll_to_bottom)

    def _on_sheet_changed(self, sheet_name: str) -> None:
        if sheet_name and sheet_name != self._active_sheet:
            self._active_sheet = sheet_name
            self.reload_from_excel(scroll_to_bottom=True)

    def _apply_filter(self, scroll_to_bottom: bool = False) -> None:
        q = self.filter_edit.text().strip().lower()
        if q:
            vis = [
                (rnum, vals)
                for (rnum, vals) in self._all_rows
                if any(q in v.lower() for v in vals)
            ]
        else:
            vis = list(self._all_rows)
        self._visible_rows = vis

        self.table.setUpdatesEnabled(False)
        self.table.clear()
        self.table.setColumnCount(len(self._headers))
        self.table.setHorizontalHeaderLabels(self._headers)
        self.table.setRowCount(len(vis))

        hdr = self.table.horizontalHeader()
        for c_i in range(len(self._headers)):
            mode = QHeaderView.ResizeMode.Stretch if len(self._headers) <= 6 else QHeaderView.ResizeMode.Interactive
            hdr.setSectionResizeMode(c_i, mode)
            if len(self._headers) > 6:
                self.table.setColumnWidth(c_i, 150 if self._col_kinds[c_i] in ("client", "text", "device") else 108)

        total_money = 0
        for row_i, (_excel_r, vals) in enumerate(vis):
            for c_i, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c_i in self._money_cols:
                    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    it.setForeground(QColor("#145A32"))
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                    total_money += parse_money_amount(val)
                self.table.setItem(row_i, c_i, it)

        self.table.setUpdatesEnabled(True)
        if self._money_cols and total_money > 0:
            self.sum_badge.setText(f"Итого: {total_money:,} ₽".replace(",", " "))
            self.sum_badge.setVisible(True)
        else:
            self.sum_badge.setVisible(False)

        if scroll_to_bottom and vis:
            QTimer.singleShot(20, self.table.scrollToBottom)
        self._on_selection_changed()

    def _on_selection_changed(self) -> None:
        sel = self.table.selectionModel()
        if not sel:
            self.selection_summary_changed.emit(0, 0)
            return
        rows = sorted({i.row() for i in sel.selectedRows()})
        tot = 0
        for r_i in rows:
            if 0 <= r_i < len(self._visible_rows):
                vals = self._visible_rows[r_i][1]
                for mc in self._money_cols:
                    if mc < len(vals):
                        tot += parse_money_amount(vals[mc])
        self.selection_summary_changed.emit(len(rows), tot)

    def _add_row_now(self) -> None:
        if not self._form_widgets:
            return
        vals = [_read_smart_field_value(w, k) for w, k in zip(self._form_widgets, self._col_kinds)]
        if not any(v for v in vals):
            QMessageBox.warning(self, "Проверка", "Заполните хотя бы одно поле перед добавлением.")
            return
        try:
            append_local_excel_row(self.file_path(), self._active_sheet, self._headers, vals)
        except PermissionError:
            QMessageBox.warning(
                self,
                "Файл занят в Excel",
                f"Не удалось сохранить изменения в файл «{self.file_path().name}».\n"
                "Закройте этот файл в Microsoft Excel и нажмите «Добавить» ещё раз.",
            )
            return
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка записи Excel", str(exc))
            return

        for w, k in zip(self._form_widgets, self._col_kinds):
            _reset_smart_field_value(w, k, self.config)
        self.reload_from_excel(scroll_to_bottom=True)
        self.status_message.emit(f"Строка сохранена в «{self.file_path().name}» ({self._active_sheet})")

    def _selected_visible_entries(self) -> List[Tuple[int, List[str]]]:
        sel = self.table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [self._visible_rows[i] for i in idxs if 0 <= i < len(self._visible_rows)]

    def _edit_selected_row(self) -> None:
        entries = self._selected_visible_entries()
        if not entries:
            QMessageBox.information(self, "Редактирование", "Выберите строку в таблице.")
            return
        excel_r, vals = entries[0]
        dlg = _LocalRowEditDialog(
            headers=self._headers,
            kinds=self._col_kinds,
            values=vals,
            cache_db=self.cache_db,
            config=self.config,
            palette_cfg=self.palette_cfg,
            row_num=excel_r,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_local_excel_row(self.file_path(), self._active_sheet, excel_r, dlg.result_values())
        except PermissionError:
            QMessageBox.warning(
                self,
                "Файл занят в Excel",
                f"Закройте файл «{self.file_path().name}» в Excel и повторите сохранение.",
            )
            return
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка сохранения Excel", str(exc))
            return
        self.reload_from_excel(scroll_to_bottom=False)
        self.status_message.emit(f"Строка #{excel_r} обновлена в «{self.file_path().name}»")

    def _duplicate_selected_row(self) -> None:
        entries = self._selected_visible_entries()
        if not entries:
            return
        _rnum, vals = entries[-1]
        new_vals = list(vals)
        for idx, k in enumerate(self._col_kinds):
            if k == "date":
                new_vals[idx] = datetime.now().strftime("%d.%m.%Y")
        try:
            append_local_excel_row(self.file_path(), self._active_sheet, self._headers, new_vals)
        except PermissionError:
            QMessageBox.warning(self, "Файл занят в Excel", f"Закройте «{self.file_path().name}» в Excel и повторите.")
            return
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка", str(exc))
            return
        self.reload_from_excel(scroll_to_bottom=True)
        self.status_message.emit("Строка продублирована в конец листа")

    def _delete_selected_rows(self) -> None:
        entries = self._selected_visible_entries()
        if not entries:
            QMessageBox.information(self, "Удаление", "Выделите одну или несколько строк.")
            return
        ans = QMessageBox.question(
            self,
            "Удаление строк",
            f"Удалить выбранные строки ({len(entries)} шт.) из файла «{self.file_path().name}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_local_excel_rows(self.file_path(), self._active_sheet, [r for r, _v in entries])
        except PermissionError:
            QMessageBox.warning(self, "Файл занят в Excel", f"Закройте «{self.file_path().name}» в Excel и повторите.")
            return
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка удаления", str(exc))
            return
        self.reload_from_excel(scroll_to_bottom=False)
        self.status_message.emit(f"Удалено строк: {len(entries)}")

    def _copy_selected_text(self) -> None:
        entries = self._selected_visible_entries()
        if not entries:
            return
        QApplication.clipboard().setText("\n".join("\t".join(v) for _r, v in entries))
        self.status_message.emit(f"Скопировано строк: {len(entries)}")

    def _show_context_menu(self, pos: QPoint) -> None:
        item = self.table.itemAt(pos)
        if item is not None:
            sm = self.table.selectionModel()
            sel_rows = {i.row() for i in sm.selectedRows()} if sm else set()
            if item.row() not in sel_rows:
                self.table.selectRow(item.row())
        entries = self._selected_visible_entries()
        menu = QMenu(self)
        a_ed = QAction("Редактировать", menu)
        a_ed.setEnabled(bool(entries))
        a_ed.triggered.connect(self._edit_selected_row)
        menu.addAction(a_ed)

        a_dup = QAction("Дублировать вниз", menu)
        a_dup.setEnabled(bool(entries))
        a_dup.triggered.connect(self._duplicate_selected_row)
        menu.addAction(a_dup)

        a_cp = QAction("Копировать", menu)
        a_cp.setEnabled(bool(entries))
        a_cp.triggered.connect(self._copy_selected_text)
        menu.addAction(a_cp)

        menu.addSeparator()
        a_del = QAction("Удалить выделенные", menu)
        a_del.setEnabled(bool(entries))
        a_del.triggered.connect(self._delete_selected_rows)
        menu.addAction(a_del)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _open_in_excel(self) -> None:
        fpath = self.file_path()
        if not fpath.exists():
            QMessageBox.warning(self, "Файл не найден", f"Файл не найден:\n{fpath}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(fpath.resolve())))

    def _open_print(self) -> None:
        entries = self._selected_visible_entries()
        rows = [v for _r, v in (entries if entries else self._visible_rows)]
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        title = f"{self.local_cfg.get('name') or self.file_path().stem} — {self._active_sheet}"
        dlg = _LocalPrintDialog(title, self._headers, rows, self._money_cols, parent=self)
        dlg.exec()
