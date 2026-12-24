import re
from datetime import datetime, timedelta
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QEvent,
    QMarginsF,
    QModelIndex,
    QPoint,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QPageLayout, QPainter, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyle,
    QTableView,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import OFFLINE_ROW_BASE, CacheDB, is_individual_client, make_tech_mark_key
from app.config import AppConfig
from app.date_utils import date_sort_key, normalize_date_str
from app.employee_tab import _norm_org_key, resolve_ctrl_shortcut_key
from app.table_prefs import DENSITY_ROW_HEIGHT
from app.table_settings_dialog import TableSettingsDialog
from app.themes import get_theme_palette
from app.widgets import (
    FL_DISPLAY,
    ROLE_CLIENT_GROUP_PARITY,
    ROLE_COMMENT,
    ROLE_IS_BILLED,
    ROLE_IS_END_CLIENT,
    ROLE_IS_NEW_CLIENT,
    ROLE_DAY_HEADER,
    ROLE_DAY_HEADER_COUNT,
    ROLE_IS_NEW_DAY,
    ROLE_PENDING,
    ROLE_WEAR,
    ArrowTabNavigator,
    CalendarJumpButton,
    LiveSearchBox,
    PrinterWorksPopupButton,
    RepairPopupButton,
    StyledTableDelegate,
    TableGearOverlay,
    UnifiedDatePicker,
    UnifiedSelectBox,
    format_russian_day_banner,
    make_alert_icon,
    make_toolbar_gear_button,
    parse_flexible_date,
    setup_persistent_header,
)

PRINTER_SEARCH_PALETTE = {
    "bg": "#EEF4F8",
    "card": "#F5FAFD",
    "border": "#BDD4E3",
    "header": "#1B4F72",
    "header_sep": "#2874A6",
    "accent": "#2874A6",
    "accent_hover": "#1F618D",
    "selection": "#D6EAF8",
    "selection_text": "#1B4F72",
    "dot": "#3498DB",
}


MAX_REASONABLE_PRICE_RUB = 10_000_000
MAX_QT_SIGNAL_INT = 2_000_000_000


def _make_printer_fingerprint(rec: Dict[str, Any]) -> Dict[str, str]:
    return {
        "client": str(rec.get("client") or "").strip(),
        "device": str(rec.get("device") or "").strip(),
        "serial": str(rec.get("serial") or "").strip(),
        "work": str(rec.get("work") or "").strip(),
        "date_str": normalize_date_str(str(rec.get("date_str") or "")),
    }


def evaluate_cost_sum(cost_raw: str) -> int:
    """Safely sums cost expressions like '1200+1500+300' or '800+' -> int rubles (clamped against overflow)."""
    s = str(cost_raw or "").strip()
    if not s:
        return 0
    total = 0
    for part in s.replace(",", ".").split("+"):
        m = re.search(r"\d+(?:\.\d+)?", part)
        if m:
            try:
                val = int(round(float(m.group(0))))
                if 0 < val <= MAX_QT_SIGNAL_INT:
                    total = min(MAX_QT_SIGNAL_INT, total + val)
            except (ValueError, OverflowError):
                pass
    return total


def format_rub_int(val: int) -> str:
    n = int(val or 0)
    return f"{n:,} ₽".replace(",", " ")


_WORK_PAREN_PRICE_RE = re.compile(r"\(\s*(\d[\d\s]*|\?)\s*(?:₽|руб\.?|р\.?)?\s*\)", re.IGNORECASE)


def extract_prices_from_work_text(work_text: str) -> Tuple[int, bool, int]:
    """
    Extracts sum of '(1200)' price tags in work_text -> (total_rub, has_unknown_qmark, count_tags).
    Ignores numbers > 10 000 000 (e.g. phone numbers, serials, or typos in parens) to prevent UI overflow.
    """
    s = str(work_text or "")
    total = 0
    has_unk = False
    cnt = 0
    for m in _WORK_PAREN_PRICE_RE.finditer(s):
        tok = m.group(1).strip()
        if tok == "?":
            has_unk = True
            cnt += 1
            continue
        digits = re.sub(r"\s+", "", tok)
        if digits.isdigit():
            val = int(digits)
            if 0 < val <= MAX_REASONABLE_PRICE_RUB:
                total = min(MAX_QT_SIGNAL_INT, total + val)
                cnt += 1
    return total, has_unk, cnt


def compute_printer_row_total(work_text: str, cost_raw: str) -> Tuple[int, bool]:
    c_str = str(cost_raw or "").strip()
    w_tot, w_unk, _w_cnt = extract_prices_from_work_text(work_text)
    if c_str:
        c_tot = evaluate_cost_sum(c_str)
        c_unk = ("?" in c_str) or c_str.endswith("+") or w_unk
        if c_tot > 0:
            return c_tot, c_unk
        if w_tot > 0:
            return w_tot, c_unk
        return 0, c_unk
    return w_tot, w_unk


def format_printer_total_display(work_text: str, cost_raw: str) -> Tuple[str, bool]:
    tot, is_unk = compute_printer_row_total(work_text, cost_raw)
    if tot > 0:
        return format_rub_int(tot) + ("*" if is_unk else ""), is_unk
    if is_unk:
        return "уточн.", True
    raw = str(cost_raw or "").strip()
    return raw, False


def build_printers_print_html(rows: List[Dict[str, Any]], title: str = "Журнал ремонта техники") -> str:
    today_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    total_cost = sum(evaluate_cost_sum(str(r.get("cost") or "")) for r in rows)
    tr_list = []
    for idx, r in enumerate(rows):
        bg = "#F7FBFD" if idx % 2 == 1 else "#FFFFFF"
        td = f"padding:4px 6px;border-bottom:1px solid #D6E4EC;font-size:8.4pt;background:{bg};vertical-align:top;"
        client = str(r.get("client") or "")
        if is_individual_client(client):
            client = FL_DISPLAY
        cost_raw = str(r.get("cost") or "").strip()
        tr_list.append(
            f"<tr>"
            f"<td style='{td}'><b>{escape(client)}</b></td>"
            f"<td style='{td}white-space:nowrap;'>{escape(str(r.get('receipt') or ''))}</td>"
            f"<td style='{td}'>{escape(str(r.get('device') or ''))}</td>"
            f"<td style='{td}font-family:Consolas,monospace;font-size:8pt;'>{escape(str(r.get('serial') or ''))}</td>"
            f"<td style='{td}text-align:right;'>{escape(str(r.get('counter') or ''))}</td>"
            f"<td style='{td}'>{escape(str(r.get('work') or ''))}</td>"
            f"<td style='{td}text-align:center;'>{escape(str(r.get('master') or ''))}</td>"
            f"<td style='{td}text-align:center;white-space:nowrap;'>{escape(normalize_date_str(str(r.get('date_str') or '')))}</td>"
            f"<td style='{td}text-align:right;white-space:nowrap;font-weight:bold;color:#1B4F72;'>{escape(cost_raw)}</td>"
            f"</tr>"
        )
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1C2833; margin: 0; padding: 6px 8px; }}</style>
</head><body>
  <div style="font-size:12.5pt;font-weight:bold;color:#1B4F72;margin-bottom:2px;">{escape(title)}</div>
  <div style="font-size:8.3pt;color:#566573;margin-bottom:8px;">
    Записей: <b>{len(rows)}</b> &nbsp;•&nbsp; Сумма стоимостей: <b>{format_rub_int(total_cost)}</b> &nbsp;•&nbsp; Сформировано: {today_str}
  </div>
  <table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;">
    <thead>
      <tr>
        <th style="text-align:left;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Клиент</th>
        <th style="text-align:left;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Квитанция</th>
        <th style="text-align:left;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Техника</th>
        <th style="text-align:left;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">S/n</th>
        <th style="text-align:right;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Счётчик</th>
        <th style="text-align:left;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Вып. работа</th>
        <th style="text-align:center;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Мастер</th>
        <th style="text-align:center;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Дата</th>
        <th style="text-align:right;padding:5px 6px;font-size:8.2pt;background:#1B4F72;color:#FFFFFF;">Стоимость</th>
      </tr>
    </thead>
    <tbody>{"".join(tr_list)}</tbody>
  </table>
</body></html>"""


class PrinterPrintPreviewDialog(QDialog):
    def __init__(self, rows: List[Dict[str, Any]], title: str = "Ремонт техники", parent=None):
        super().__init__(parent)
        self._html = build_printers_print_html(rows, title=title)
        self.setWindowTitle("Печать журнала техники / PDF")
        self.resize(940, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        browser = QTextBrowser()
        browser.setHtml(self._html)
        browser.setStyleSheet("background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px;")
        root.addWidget(browser, 1)

        btns = QHBoxLayout()
        b_pdf = QPushButton("Сохранить в PDF...")
        b_pdf.clicked.connect(self._save_pdf)
        b_print = QPushButton("Печать...")
        b_print.setObjectName("PrimaryBtn")
        b_print.clicked.connect(self._print_now)
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.reject)
        btns.addWidget(b_pdf)
        btns.addWidget(b_print)
        btns.addStretch(1)
        btns.addWidget(b_close)
        root.addLayout(btns)

    @staticmethod
    def _configure_printer(printer: QPrinter) -> None:
        try:
            printer.setPageOrientation(QPageLayout.Orientation.Landscape)
            printer.setPageMargins(QMarginsF(8, 8, 8, 8), QPageLayout.Unit.Millimeter)
        except Exception:
            pass

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._configure_printer(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)
            self.accept()

    def _save_pdf(self) -> None:
        default_name = f"Принтеры_{datetime.now().strftime('%Y-%m-%d')}.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить журнал техники в PDF", default_name, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self._configure_printer(printer)
        doc = QTextDocument()
        doc.setHtml(self._html)
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Файл сохранён:\n{path}")


class PrinterInfoDialog(QDialog):
    """View / Edit / Delete dialog for a single equipment repair record."""

    show_serial_history_requested = Signal(str)
    record_edited = Signal(dict)
    delete_requested = Signal(dict)

    def __init__(
        self,
        record: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        can_edit: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.record = dict(record)
        self.config = config
        self.cache_db = cache_db
        self.can_edit = bool(can_edit) and not bool(record.get("is_archive"))

        sn_title = f"S/n {record.get('serial')}" if record.get("serial") else "без S/n"
        self.setWindowTitle(f"Техника — {record.get('device') or 'Запись'} ({sn_title})")
        self.resize(620, 505)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_view_page())
        self.stack.addWidget(self._build_edit_page())
        root.addWidget(self.stack, 1)

    @staticmethod
    def _val_lbl(html: str, wrap: bool = False) -> QLabel:
        lbl = QLabel(html)
        lbl.setWordWrap(wrap)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    def _build_view_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        top = QHBoxLayout()
        loc = QLabel(
            f"<b>{escape(str(self.record.get('file_name') or 'Принтеры'))}</b> / лист "
            f"<b>{escape(str(self.record.get('sheet_name') or ''))}</b> "
            f"(строка {self.record.get('row_num') or '?'})"
        )
        loc.setStyleSheet("color: #566573;")
        top.addWidget(loc, 1)

        if self.record.get("is_archive"):
            ro = QLabel("🔒 Только чтение (архив)")
            ro.setStyleSheet(
                "background: #EAECEE; color: #566573; font-weight: 600; padding: 2px 8px; border-radius: 4px;"
            )
            top.addWidget(ro)
        if self.record.get("pending"):
            pend = QLabel("Ожидает отправки")
            pend.setStyleSheet(
                "background: #FEF5E7; color: #B9770E; border: 1px solid #F5B041; "
                "font-weight: 600; padding: 2px 8px; border-radius: 4px;"
            )
            top.addWidget(pend)
        lay.addLayout(top)

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(14, 12, 14, 12)

        client = str(self.record.get("client") or "—")
        if is_individual_client(client):
            client = FL_DISPLAY
        cost_raw = str(self.record.get("cost") or "").strip()
        cost_sum = evaluate_cost_sum(cost_raw)
        if cost_raw and "+" in cost_raw and cost_sum > 0:
            cost_disp = f"<b>{escape(cost_raw)}</b>  =  <b>{format_rub_int(cost_sum)}</b>"
        elif cost_raw:
            cost_disp = f"<b>{escape(cost_raw)}</b>"
        else:
            cost_disp = "—"

        form.addRow("Клиент:", self._val_lbl(f"<b>{escape(client)}</b>"))
        form.addRow("Квитанция:", self._val_lbl(f"<b>{escape(str(self.record.get('receipt') or '—'))}</b>"))
        form.addRow("Принтер / Техника:", self._val_lbl(f"<b>{escape(str(self.record.get('device') or '—'))}</b>"))
        form.addRow(
            "S/n и Счётчик:",
            self._val_lbl(
                f"S/n: <b>{escape(str(self.record.get('serial') or '—'))}</b>  •  "
                f"Счётчик: <b>{escape(str(self.record.get('counter') or '—'))}</b>"
            ),
        )
        form.addRow("Вып. работа:", self._val_lbl(escape(str(self.record.get("work") or "—")), wrap=True))
        form.addRow(
            "Мастер и дата:",
            self._val_lbl(
                f"<b>{escape(str(self.record.get('master') or '—'))}</b>  •  "
                f"{escape(normalize_date_str(str(self.record.get('date_str') or '—')))}"
            ),
        )
        form.addRow("Стоимость:", self._val_lbl(cost_disp))
        comment_str = str(self.record.get("comment") or "").strip()
        if comment_str:
            comm_lbl = self._val_lbl(escape(comment_str), wrap=True)
            comm_lbl.setStyleSheet(
                "QLabel { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; "
                "border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
            )
            form.addRow("Комментарий (!):", comm_lbl)
        else:
            form.addRow("Комментарий:", self._val_lbl("<span style='color:#7F8C8D;'>—</span>"))
        lay.addWidget(card)
        lay.addStretch(1)

        btns = QHBoxLayout()
        sn = str(self.record.get("serial") or "").strip()
        if sn:
            b_hist = QPushButton(f"Вся история S/n {sn}")
            b_hist.clicked.connect(self._jump_serial_history)
            btns.addWidget(b_hist)

        if self.can_edit:
            b_ed = QPushButton("Редактировать")
            b_ed.clicked.connect(lambda: self.stack.setCurrentIndex(1))
            btns.addWidget(b_ed)

            b_del = QPushButton("Удалить запись")
            b_del.setStyleSheet(
                "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; font-weight: 600; }"
                "QPushButton:hover { background: #FADBD8; }"
            )
            b_del.clicked.connect(self._request_delete)
            btns.addWidget(b_del)

        btns.addStretch(1)
        b_close = QPushButton("Закрыть")
        b_close.setObjectName("PrimaryBtn")
        b_close.clicked.connect(self.accept)
        btns.addWidget(b_close)
        lay.addLayout(btns)
        return page

    def _build_edit_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(12, 10, 12, 10)

        self.ed_client = LiveSearchBox(
            placeholder="Организация, квитанция а00... или Физ. лицо...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.ed_client.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        cl = str(self.record.get("client") or "")
        self.ed_client.setText(FL_DISPLAY if is_individual_client(cl) else cl)

        self.ed_receipt = QLineEdit(str(self.record.get("receipt") or ""))
        self.ed_receipt.setFixedHeight(28)
        self.ed_receipt.setMaximumWidth(160)
        self.ed_receipt.setPlaceholderText("№ квитанции (а00...)")

        self.ed_device = LiveSearchBox(placeholder="Модель принтера / МФУ / ПК...", select_all_on_focus=True)
        self.ed_device.set_items(self.cache_db.get_all_devices(by_frequency=True), keep_text=False)
        self.ed_device.setText(str(self.record.get("device") or ""))

        self.ed_serial = QLineEdit(str(self.record.get("serial") or ""))
        self.ed_serial.setFixedHeight(28)
        self.ed_counter = QLineEdit(str(self.record.get("counter") or ""))
        self.ed_counter.setFixedHeight(28)
        self.ed_work = QLineEdit(str(self.record.get("work") or ""))
        self.ed_work.setFixedHeight(28)
        self.ed_work.textEdited.connect(self._on_edit_work_changed)
        self.ed_master = QLineEdit(str(self.record.get("master") or ""))
        self.ed_master.setFixedHeight(28)
        self.ed_master.setPlaceholderText("Один мастер или двое через запятую")
        self.ed_date = QLineEdit(normalize_date_str(str(self.record.get("date_str") or "")))
        self.ed_date.setFixedHeight(28)
        self.ed_date.setMaximumWidth(120)
        self.ed_cost = QLineEdit(str(self.record.get("cost") or ""))
        self.ed_cost.setFixedHeight(28)
        self.ed_cost.setPlaceholderText("Например: 1200 или 1200+1500")
        self.ed_comment = QLineEdit(str(self.record.get("comment") or ""))
        self.ed_comment.setFixedHeight(28)
        self.ed_comment.setPlaceholderText("Комментарий (помечает строку красным знаком !)...")

        form.addRow("Клиент:", self.ed_client)
        form.addRow("Квитанция:", self.ed_receipt)
        form.addRow("Техника:", self.ed_device)
        form.addRow("S/n:", self.ed_serial)
        form.addRow("Счётчик:", self.ed_counter)
        form.addRow("Вып. работа:", self.ed_work)
        form.addRow("Мастер:", self.ed_master)
        form.addRow("Дата:", self.ed_date)
        form.addRow("Стоимость:", self.ed_cost)
        form.addRow("Комментарий:", self.ed_comment)
        lay.addWidget(card)
        lay.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_back = QPushButton("Отмена")
        b_back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        b_save = QPushButton("Сохранить изменения")
        b_save.setObjectName("PrimaryBtn")
        b_save.clicked.connect(self._save_edits)
        btns.addWidget(b_back)
        btns.addWidget(b_save)
        lay.addLayout(btns)
        return page

    def _jump_serial_history(self) -> None:
        sn = str(self.record.get("serial") or "").strip()
        if sn:
            self.show_serial_history_requested.emit(sn)
            self.accept()

    def _request_delete(self) -> None:
        ans = QMessageBox.question(
            self,
            "Удаление записи",
            "Удалить эту запись по технике? (Отменить можно по Ctrl+Z)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(dict(self.record))
            self.accept()

    def _on_edit_work_changed(self, text: str) -> None:
        w_tot, w_unk, w_cnt = extract_prices_from_work_text(text)
        if w_cnt > 0 and (w_tot > 0 or w_unk):
            val_str = (str(w_tot) if w_tot > 0 else "") + ("+?" if w_unk else "")
            if val_str == "+?" or not val_str:
                val_str = "?"
            self.ed_cost.setText(val_str)

    def _save_edits(self) -> None:
        client = self.ed_client.text().strip()
        device = self.ed_device.text().strip()
        work = self.ed_work.text().strip()
        if not client or not work:
            QMessageBox.warning(self, "Проверка", "Укажите Клиента и выполненную работу.")
            return
        updated = dict(self.record)
        updated["client"] = FL_DISPLAY if is_individual_client(client) else client
        updated["receipt"] = self.ed_receipt.text().strip()
        updated["device"] = device
        updated["serial"] = self.ed_serial.text().strip()
        updated["counter"] = self.ed_counter.text().strip()
        updated["work"] = work
        updated["master"] = self.ed_master.text().strip()
        updated["date_str"] = normalize_date_str(self.ed_date.text().strip())
        updated["work_time"] = ""
        updated["cost"] = self.ed_cost.text().strip()
        updated["comment"] = self.ed_comment.text().strip()
        self.record_edited.emit(updated)
        self.accept()


ROLE_UNFINISHED = int(Qt.ItemDataRole.UserRole) + 91


class WorkCellAccentDelegate(StyledTableDelegate):
    """
    Highlights ONLY the 'Вып. работа' cell with a soft pastel peach fill and thin vertical
    orange accent stripe on the left edge when a printer/computer repair is marked unfinished.
    """

    def __init__(self, *args, unfinished_work_col: int = 5, **kwargs):
        super().__init__(*args, **kwargs)
        self._unfinished_work_col = int(unfinished_work_col)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        super().paint(painter, option, index)
        if index.column() != self._unfinished_work_col:
            return
        if not bool(index.data(ROLE_UNFINISHED)):
            return
        is_sel = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = option.rect
        painter.save()
        try:
            if not is_sel:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                painter.fillRect(rect.adjusted(0, 0, -1, -1), QColor("#FFE8D2"))
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.fillRect(rect.left(), rect.top(), 3, rect.height(), QColor("#EB7A1C"))
        finally:
            painter.restore()


class PrintersTableModel(QAbstractTableModel):
    BASE_HEADERS = ["Клиент", "Квитанция", "Техника", "S/n", "Счётчик", "Вып. работа", "Мастер", "Итого"]
    SEARCH_HEADERS = ["Лист"] + BASE_HEADERS

    def __init__(self, prefs: Dict[str, Any], show_sheet_col: bool = False, parent=None):
        super().__init__(parent)
        self._show_sheet_col = bool(show_sheet_col)
        self.HEADERS = self.SEARCH_HEADERS if self._show_sheet_col else self.BASE_HEADERS
        self._raw_rows: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []
        self._meta: List[Dict[str, Any]] = []
        self._prefs: Dict[str, Any] = prefs
        self._unfinished_marks: set = set()

    def set_unfinished_marks(self, marks: set) -> None:
        self._unfinished_marks = set(marks or ())
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self.HEADERS) - 1))

    @staticmethod
    def _record_mark_key(rec: Dict[str, Any]) -> str:
        scope = str(rec.get("_source") or "printers").strip().lower()
        sh = str(rec.get("_orig_sheet_name") or rec.get("sheet_name") or "").strip()
        return make_tech_mark_key(scope, str(rec.get("file_id") or ""), sh, int(rec.get("row_num") or 0))

    def set_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = prefs
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self.HEADERS) - 1))

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._raw_rows = list(rows or [])
        self._build_display_rows()
        self.endResetModel()

    def _build_display_rows(self) -> None:
        display: List[Dict[str, Any]] = []
        meta: List[Dict[str, Any]] = []

        # Group consecutive records by (sheet_name if search else '', normalized day key)
        groups: List[Tuple[str, str, List[Dict[str, Any]]]] = []
        for rec in self._raw_rows:
            sh = str(rec.get("sheet_name") or "") if self._show_sheet_col else ""
            raw_d = normalize_date_str(str(rec.get("date_str") or ""))
            d_key = date_sort_key(raw_d) if raw_d else ""
            g_key = f"{sh}|{d_key}"
            if groups and groups[-1][0] == g_key:
                groups[-1][2].append(rec)
            else:
                groups.append((g_key, raw_d, [rec]))

        for _g_key, d_str, grp_recs in groups:
            banner_lbl = format_russian_day_banner(d_str)
            if self._show_sheet_col:
                sh_lbl = str(grp_recs[0].get("sheet_name") or "").strip()
                if sh_lbl:
                    banner_lbl = f"{banner_lbl}  •  Лист «{sh_lbl}»"
            display.append(
                {
                    "_is_day_header": True,
                    "date_str": d_str,
                    "header_label": banner_lbl,
                    "day_count": len(grp_recs),
                }
            )
            meta.append(
                {
                    "is_day_header": True,
                    "is_new_day": False,
                    "is_new_client": False,
                    "is_end_client": False,
                    "parity": 0,
                }
            )
            parity = 0
            prev_client = ""
            day_start_idx = len(meta)
            for idx_in_day, rec in enumerate(grp_recs):
                c_key = _norm_org_key(str(rec.get("client") or ""))
                is_new_client = (idx_in_day == 0) or (c_key != prev_client) or (c_key == "__fl__")
                if idx_in_day > 0 and is_new_client:
                    parity = 1 - parity
                display.append(rec)
                meta.append(
                    {
                        "is_day_header": False,
                        "is_new_day": False,
                        "is_new_client": is_new_client,
                        "is_end_client": False,
                        "parity": parity,
                    }
                )
                prev_client = c_key
            day_end_idx = len(meta)
            for k in range(day_start_idx, day_end_idx):
                if k == day_end_idx - 1 or meta[k + 1]["is_new_client"]:
                    meta[k]["is_end_client"] = True

        self._rows = display
        self._meta = meta

    def is_day_header_row(self, row: int) -> bool:
        if 0 <= row < len(self._meta):
            return bool(self._meta[row].get("is_day_header", False))
        return False

    def is_new_day_row(self, row: int) -> bool:
        return False

    def client_batch_row_indices(self, row: int) -> List[int]:
        """Returns all consecutive data row indices belonging to the same client batch on that day."""
        n = len(self._rows)
        if not (0 <= row < n) or len(self._meta) != n or self.is_day_header_row(row):
            return []
        start = row
        while start > 0 and not self.is_day_header_row(start - 1) and not self._meta[start].get("is_new_client", True):
            start -= 1
        end = row
        while end + 1 < n and not self.is_day_header_row(end + 1) and not self._meta[end + 1].get("is_new_client", True):
            end += 1
        return list(range(start, end + 1))

    def all_rows(self) -> List[Dict[str, Any]]:
        return list(self._raw_rows)

    def last_data_row(self) -> Optional[Dict[str, Any]]:
        return self._raw_rows[-1] if self._raw_rows else None

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            r = self._rows[row]
            if r.get("_is_day_header"):
                return None
            return r
        return None

    def find_first_row_for_qdate(self, target: QDate) -> int:
        if not target or not target.isValid() or not self._rows:
            return -1
        for i, rec in enumerate(self._rows):
            qd = parse_flexible_date(str(rec.get("date_str") or ""))
            if qd and qd == target:
                return i
        best_idx = -1
        best_diff = 10**9
        for i, rec in enumerate(self._rows):
            qd = parse_flexible_date(str(rec.get("date_str") or ""))
            if qd:
                diff = abs(qd.daysTo(target))
                if diff < best_diff:
                    best_diff = diff
                    best_idx = i
        return best_idx

    def flags(self, index: QModelIndex):
        _item_flag = getattr(Qt, "ItemFlag", Qt)
        if not index.isValid():
            return _item_flag.NoItemFlags
        if self.is_day_header_row(index.row()):
            return _item_flag.ItemIsEnabled
        return super().flags(index)

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r_idx = index.row()
        rec = self._rows[r_idx]
        m = self._meta[r_idx] if r_idx < len(self._meta) else {}

        if rec.get("_is_day_header"):
            if role == ROLE_DAY_HEADER:
                return str(rec.get("header_label") or "")
            if role == ROLE_DAY_HEADER_COUNT:
                return int(rec.get("day_count") or 0)
            return None

        col = index.column()
        c_off = 1 if self._show_sheet_col else 0

        if role == Qt.ItemDataRole.DisplayRole:
            if self._show_sheet_col and col == 0:
                return rec.get("sheet_name", "")
            bcol = col - c_off
            if bcol == 0:
                cl = str(rec.get("client") or "").strip()
                return FL_DISPLAY if is_individual_client(cl) else cl
            if bcol == 1:
                return rec.get("receipt", "")
            if bcol == 2:
                return rec.get("device", "")
            if bcol == 3:
                return rec.get("serial", "")
            if bcol == 4:
                return rec.get("counter", "")
            if bcol == 5:
                return rec.get("work", "")
            if bcol == 6:
                return rec.get("master", "")
            if bcol == 7:
                disp, _unk = format_printer_total_display(str(rec.get("work") or ""), str(rec.get("cost") or ""))
                return disp
            return ""

        if role == Qt.ItemDataRole.FontRole:
            scale = max(0.85, min(1.4, float(self._prefs.get("scale_pct", 100)) / 100.0))
            pt = max(8.0, round(10.0 * scale, 1))
            bcol = col - c_off
            family = (
                "Consolas"
                if (bcol == 3 and self._prefs.get("mono_number", False))
                else str(self._prefs.get("font_family", "Segoe UI"))
            )
            f = QFont(family)
            f.setPointSizeF(pt)
            if bcol == 7:
                f.setBold(True)
            return f

        if role == ROLE_DAY_HEADER:
            return ""
        if role == ROLE_IS_NEW_DAY:
            return False
        if role == ROLE_IS_NEW_CLIENT:
            return bool(m.get("is_new_client", True))
        if role == ROLE_IS_END_CLIENT:
            return bool(m.get("is_end_client", True))
        if role == ROLE_CLIENT_GROUP_PARITY:
            return int(m.get("parity", 0))
        if role == ROLE_IS_BILLED:
            return bool(rec.get("billed"))
        if role == ROLE_COMMENT:
            return str(rec.get("comment") or "").strip()
        if role == ROLE_WEAR:
            return 0
        if role == ROLE_PENDING:
            return bool(rec.get("pending"))
        if role == ROLE_UNFINISHED:
            mk = self._record_mark_key(rec)
            return bool(mk and mk in self._unfinished_marks)

        if role == Qt.ItemDataRole.ForegroundRole:
            bcol = col - c_off
            if rec.get("pending"):
                return QBrush(QColor("#7D6608"))
            if bcol == 7:
                _d, is_unk = format_printer_total_display(str(rec.get("work") or ""), str(rec.get("cost") or ""))
                return QBrush(QColor("#B9770E" if is_unk else "#145A32"))

        if role == Qt.ItemDataRole.ToolTipRole:
            bcol = col - c_off
            comment = str(rec.get("comment") or "").strip()
            if bcol == 7:
                c_raw = str(rec.get("cost") or "").strip()
                tot, is_unk = compute_printer_row_total(str(rec.get("work") or ""), c_raw)
                if c_raw and ("+" in c_raw or "?" in c_raw):
                    return f"Расшифровка: {c_raw}  →  Итого: {format_rub_int(tot)}" + (" (требует уточнения)" if is_unk else "")
                if tot > 0:
                    return f"Итого: {format_rub_int(tot)}"
            if bcol == 5:
                w_str = str(rec.get("work") or "").strip()
                mk_u = self._record_mark_key(rec)
                unfin_hdr = (
                    "<div style='color:#C85A00;font-weight:700;margin-bottom:3px;'>● Вопрос не закрыт</div>"
                    if (mk_u and mk_u in self._unfinished_marks)
                    else ""
                )
                if unfin_hdr:
                    parts_tt = [unfin_hdr]
                    if w_str:
                        parts_tt.append(f"<div style='color:#1C2833;'>{escape(w_str)}</div>")
                    if comment:
                        parts_tt.append("<div style='color:#B9770E;font-weight:700;margin-top:4px;'>Комментарий:</div>")
                        parts_tt.append(f"<div style='color:#1C2833;'>{escape(comment)}</div>")
                    return "".join(parts_tt)
                if w_str and comment:
                    return (
                        f"<div style='color:#1C2833;'>{escape(w_str)}</div>"
                        "<div style='color:#B9770E;font-weight:700;margin-top:4px;'>Комментарий:</div>"
                        f"<div style='color:#1C2833;'>{escape(comment)}</div>"
                    )
                if w_str:
                    return w_str
                if comment:
                    return (
                        "<div style='color:#B9770E;font-weight:700;margin-bottom:2px;'>Комментарий:</div>"
                        f"<div style='color:#1C2833;'>{escape(comment)}</div>"
                    )
                return None
            if comment:
                return (
                    "<div style='color:#B9770E;font-weight:700;margin-bottom:2px;'>Комментарий:</div>"
                    f"<div style='color:#1C2833;'>{escape(comment)}</div>"
                )
        return None


class PrintersTab(QWidget):
    """
    Equipment / Printers Repair Journal Tab («Принтеры»):
    - Built in the exact X-Service visual style (3-row entry form, sheet switcher, read-only archive badge)
    - Historical sheet ('Принтеры', 2009-2026) is strictly Read-Only archive
    - New entries write to the active year sheet (2027) and sync to Google Sheets
    """

    request_flush_queue = Signal()
    request_sync_printers = Signal()
    request_push_lists = Signal()
    request_serial_history = Signal(str)
    status_message = Signal(str)
    unfinished_marks_changed = Signal(dict)
    data_changed = Signal()
    selection_summary_changed = Signal(int, int)

    ARCHIVE_VIEW_LIMIT = 2500

    def __init__(
        self,
        table_cfg: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        parent=None,
    ):
        super().__init__(parent)
        self.table_cfg = table_cfg
        self.config = config
        self.cache_db = cache_db
        self.active_year = config.get_printers_active_sheet()
        self.palette_cfg = get_theme_palette(
            table_cfg.get("theme", "sky"),
            table_cfg.get("custom_color", ""),
        )
        self._col_widths_key = "printers_table_v3"
        self._table_prefs: Dict[str, Any] = config.get_table_prefs("printers", is_search=False)
        if "7" not in (self._table_prefs.get("alignments") or {}):
            aln = dict(self._table_prefs.get("alignments") or {})
            aln["7"] = "right"
            self._table_prefs["alignments"] = aln
        self._undo_stack: List[Dict[str, Any]] = []
        self._custom_gap_rows = set()
        self._clipboard_records: List[Dict[str, Any]] = []

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(180)
        self._filter_timer.timeout.connect(lambda: self.reload_table(scroll_to_bottom=False))

        self._build_ui()
        self._apply_pastel_theme()
        self._setup_keyboard_navigation()
        self.reload_autocomplete()
        self.refresh_sheet_combo()
        self.apply_table_prefs(self._table_prefs)
        self.reload_table(scroll_to_bottom=True)

        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

    def _is_local_test(self) -> bool:
        return (
            str(self.table_cfg.get("spreadsheet_id") or "") == "LOCAL_PRINTERS_TEST"
            or bool(self.table_cfg.get("is_local_test"))
        )

    def _current_sheet_name(self) -> str:
        return (self.sheet_combo.currentText() or self.active_year).strip() or self.active_year

    def _is_active_sheet_selected(self) -> bool:
        if self._is_local_test():
            return True
        cur = self._current_sheet_name()
        if cur == self.active_year:
            return True
        # Show entry header on any non-archive working sheet (not only hardcoded 2027)
        return not self.cache_db.is_archive_synced(self.table_cfg["spreadsheet_id"], cur)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(7)
        root.setContentsMargins(10, 8, 10, 8)

        # ==================== 3-ROW ENTRY CARD ====================
        self.form_card = QFrame()
        self.form_card.setObjectName("PrintersFormCard")
        card_lay = QVBoxLayout(self.form_card)
        card_lay.setSpacing(7)
        card_lay.setContentsMargins(12, 9, 12, 9)

        # Row 1: Клиент | Принтер / Техника | S/n | Счётчик
        r1 = QHBoxLayout()
        r1.setSpacing(7)

        lbl_cl = QLabel("Клиент:")
        lbl_cl.setFixedWidth(64)
        lbl_cl.setStyleSheet("font-weight: 600;")
        self.client_box = LiveSearchBox(
            placeholder="Организация или Физ. лицо...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )

        lbl_rcp = QLabel("Квитанция:")
        lbl_rcp.setStyleSheet("font-weight: 600;")
        self.receipt_edit = QLineEdit()
        self.receipt_edit.setFixedHeight(28)
        self.receipt_edit.setFixedWidth(105)
        self.receipt_edit.setPlaceholderText("№ а00...")

        lbl_dev = QLabel("Техника:")
        lbl_dev.setStyleSheet("font-weight: 600;")
        self.device_box = LiveSearchBox(
            placeholder="Модель (Kyocera M2040dn, Epson L805, Системный блок...)",
            select_all_on_focus=True,
        )
        self.device_box.setMinimumWidth(190)

        lbl_sn = QLabel("S/n:")
        lbl_sn.setStyleSheet("font-weight: 600;")
        self.serial_edit = QLineEdit()
        self.serial_edit.setFixedHeight(28)
        self.serial_edit.setFixedWidth(135)
        self.serial_edit.setPlaceholderText("Серийный №")
        self.serial_edit.editingFinished.connect(self._lookup_serial)
        self.serial_edit.returnPressed.connect(self._lookup_serial)

        lbl_cnt = QLabel("Счётчик:")
        lbl_cnt.setStyleSheet("font-weight: 600;")
        self.counter_edit = QLineEdit()
        self.counter_edit.setFixedHeight(28)
        self.counter_edit.setFixedWidth(86)
        self.counter_edit.setPlaceholderText("Пробег")

        r1.addWidget(lbl_cl)
        r1.addWidget(self.client_box, 2)
        r1.addWidget(lbl_rcp)
        r1.addWidget(self.receipt_edit)
        r1.addWidget(lbl_dev)
        r1.addWidget(self.device_box, 2)
        r1.addWidget(lbl_sn)
        r1.addWidget(self.serial_edit)
        r1.addWidget(lbl_cnt)
        r1.addWidget(self.counter_edit)
        card_lay.addLayout(r1)

        # Row 2: Типовые работы ▼ | Описание выполненной работы (дополнительно / вручную)
        r2 = QHBoxLayout()
        r2.setSpacing(7)

        lbl_w = QLabel("Работа:")
        lbl_w.setFixedWidth(64)
        lbl_w.setStyleSheet("font-weight: 600;")

        self.works_btn = PrinterWorksPopupButton("Типовые работы", accent_hex=self.palette_cfg["accent"])
        self.works_btn.add_work_requested.connect(self._add_printer_work_inline)
        self.works_btn.selection_changed.connect(self._sync_cost_from_works)
        self._rebuild_printer_works()

        self.work_extra_edit = QLineEdit()
        self.work_extra_edit.setFixedHeight(28)
        self.work_extra_edit.setPlaceholderText("Доп. работа с ценой в скобках, например: замена печки (3500), кулер (800)...")
        self.work_extra_edit.textChanged.connect(lambda _t: self._sync_cost_from_works())

        r2.addWidget(lbl_w)
        r2.addWidget(self.works_btn)
        r2.addWidget(self.work_extra_edit, 1)
        card_lay.addLayout(r2)

        # Row 3: Мастер + 2-й мастер | Время | Стоимость | Дата | Добавить
        r3 = QHBoxLayout()
        r3.setSpacing(7)

        lbl_m = QLabel("Мастер:")
        lbl_m.setFixedWidth(64)
        lbl_m.setStyleSheet("font-weight: 600;")

        self.master1_box = UnifiedSelectBox(min_width=106, fixed_width=112, accent_hex=self.palette_cfg["accent"])
        lbl_m2 = QLabel("+ 2-й:")
        lbl_m2.setStyleSheet("color: #566573; font-weight: 600;")
        self.master2_box = UnifiedSelectBox(min_width=98, fixed_width=104, accent_hex=self.palette_cfg["accent"])
        self._populate_master_combos()

        lbl_cost = QLabel("Итого:")
        lbl_cost.setStyleSheet("font-weight: 600;")
        self.cost_edit = QLineEdit()
        self.cost_edit.setFixedHeight(28)
        self.cost_edit.setFixedWidth(135)
        self.cost_edit.setPlaceholderText("Авто или вручную")
        self.cost_edit.textChanged.connect(self._update_cost_hint)

        self.cost_sum_lbl = QLabel("")
        self.cost_sum_lbl.setStyleSheet("color: #1B4F72; font-weight: 700; font-size: 8.8pt;")
        self.cost_sum_lbl.setVisible(False)

        self.btn_submit = QPushButton("Добавить")
        self.btn_submit.setObjectName("TabPrimaryBtn")
        self.btn_submit.setFixedHeight(28)
        self.btn_submit.setMinimumWidth(114)
        self.btn_submit.clicked.connect(self._submit_record)

        r3.addWidget(lbl_m)
        r3.addWidget(self.master1_box)
        r3.addWidget(lbl_m2)
        r3.addWidget(self.master2_box)
        r3.addSpacing(6)
        self.lbl_comment_icon = QLabel()
        self.lbl_comment_icon.setPixmap(make_alert_icon(16).pixmap(16, 16))
        self.lbl_comment_icon.setFixedSize(18, 28)
        self.lbl_comment_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_comment_icon.setToolTip("Комментарий по технике (помечает строку в таблице красным знаком !)")
        self.lbl_comment_icon.setStyleSheet("QLabel { background: transparent; border: none; }")

        self.comment_edit = QLineEdit()
        self.comment_edit.setFixedHeight(28)
        self.comment_edit.setPlaceholderText("Комментарий для мастера / клиента (необязательно)...")

        r3.addWidget(lbl_cost)
        r3.addWidget(self.cost_edit)
        r3.addWidget(self.cost_sum_lbl)
        r3.addSpacing(8)
        r3.addWidget(self.lbl_comment_icon)
        r3.addWidget(self.comment_edit, 1)
        r3.addWidget(self.btn_submit)
        card_lay.addLayout(r3)

        root.addWidget(self.form_card)

        # ==================== TOOLBAR ====================
        tb = QHBoxLayout()
        tb.setContentsMargins(0, 0, 13, 0)
        tb.setSpacing(6)

        tb.addWidget(QLabel("Лист:"))
        self.sheet_combo = UnifiedSelectBox(min_width=102, accent_hex=self.palette_cfg["accent"])
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)
        tb.addWidget(self.sheet_combo)

        self.readonly_badge = QLabel("🔒 Только чтение (архив)")
        self.readonly_badge.setStyleSheet(
            "background: #EAECEE; color: #566573; border: 1px solid #BDC3C7; "
            "font-weight: 600; padding: 2px 8px; border-radius: 4px;"
        )
        self.readonly_badge.setVisible(False)
        tb.addWidget(self.readonly_badge)

        self.cal_jump_btn = CalendarJumpButton(
            header_hex=self.palette_cfg["header"],
            accent_hex=self.palette_cfg["accent"],
            sel_hex=self.palette_cfg["selection"],
        )
        self.cal_jump_btn.date_selected.connect(self._on_calendar_date_selected)
        tb.addWidget(self.cal_jump_btn)

        self.filter_edit = QLineEdit()
        self.filter_edit.setFixedHeight(28)
        self.filter_edit.setPlaceholderText("Фильтр по листу (S/n, клиент, квитанция, техника, работа, мастер)...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _: self._filter_timer.start())
        tb.addWidget(self.filter_edit, 1)

        self.btn_bill = QPushButton("Счёт")
        self.btn_bill.setObjectName("BillGreenBtn")
        self.btn_bill.setFixedHeight(28)
        self.btn_bill.setToolTip("Отметить выделенный блок клиента как «Счёт выставлен» (#92D050)")
        self.btn_bill.clicked.connect(lambda: self._mark_selected_billed(True))

        self.btn_unbill = QPushButton("Снять счёт")
        self.btn_unbill.setFixedHeight(28)
        self.btn_unbill.clicked.connect(lambda: self._mark_selected_billed(False))

        self.btn_print = QPushButton("Печать / PDF")
        self.btn_print.setFixedHeight(28)
        self.btn_print.clicked.connect(self._open_print_dialog)

        self.btn_sync = QPushButton("Обновить")
        self.btn_sync.setFixedHeight(28)
        self.btn_sync.clicked.connect(lambda: self.reload_table(scroll_to_bottom=False) if self._is_local_test() else self.request_sync_printers.emit())

        self.btn_table_settings = make_toolbar_gear_button(self)
        self.btn_table_settings.clicked.connect(self._open_table_settings)

        tb.addWidget(self.btn_bill)
        tb.addWidget(self.btn_unbill)
        tb.addWidget(self.btn_print)
        tb.addWidget(self.btn_sync)
        tb.addWidget(self.btn_table_settings)
        root.addLayout(tb)

        # ==================== TABLE ====================
        self.table_model = PrintersTableModel(self._table_prefs, show_sheet_col=False, parent=self)
        self.table_view = QTableView()
        self.table_view.setObjectName("PrintersTable")
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table_view.setShowGrid(False)
        self.table_view.setAlternatingRowColors(False)
        self.table_view.verticalHeader().setVisible(False)

        self.table_delegate = WorkCellAccentDelegate(
            client_col=0,
            cart_col=2,
            wear_col=-1,
            palette_cfg=self.palette_cfg,
            prefs=self._table_prefs,
            parent=self.table_view,
            vertical_lines=True,
            work_price_col=6,
            unfinished_work_col=5,
        )
        self.table_view.setItemDelegate(self.table_delegate)
        self.table_view.doubleClicked.connect(self._on_row_double_click)
        self.table_view.selectionModel().selectionChanged.connect(lambda *_: self._emit_selection_summary())
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_view.customContextMenuRequested.connect(self._show_context_menu)

        setup_persistent_header(
            self.table_view.horizontalHeader(),
            self.config,
            table_key=self._col_widths_key,
            default_widths=[170, 92, 175, 118, 72, 310, 96, 108],
        )

        root.addWidget(self.table_view, 1)

    def _apply_pastel_theme(self) -> None:
        p = self.palette_cfg
        self.setStyleSheet(
            f"""
            PrintersTab {{
                background-color: {p['bg']};
            }}
            QFrame#PrintersFormCard {{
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
            QPushButton#BillGreenBtn {{
                background-color: #EAFAF1;
                color: #145A32;
                border: 1px solid #82E0AA;
                font-weight: 600;
            }}
            QPushButton#BillGreenBtn:hover {{
                background-color: #D4EFDF;
            }}
            QTableView#PrintersTable {{
                background-color: {p['bg']};
                border: none;
                selection-background-color: {p['selection']};
                selection-color: {p['selection_text']};
            }}
            QTableView#PrintersTable QHeaderView {{
                background-color: transparent;
                border: none;
            }}
            QTableView#PrintersTable QHeaderView::section {{
                background-color: {p['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {p['header_sep']};
            }}
            QTableView#PrintersTable QHeaderView::section:first {{
                border-top-left-radius: 5px;
            }}
            QTableView#PrintersTable QHeaderView::section:last {{
                border-top-right-radius: 5px;
                border-right: none;
            }}
            """
        )

    def _setup_keyboard_navigation(self) -> None:
        nav_order = [
            self.client_box,
            self.receipt_edit,
            self.device_box,
            self.serial_edit,
            self.counter_edit,
            self.works_btn,
            self.work_extra_edit,
            self.master1_box,
            self.master2_box,
            self.cost_edit,
            self.comment_edit,
            self.btn_submit,
        ]
        for a, b in zip(nav_order, nav_order[1:]):
            self.setTabOrder(ArrowTabNavigator._inner_target(a), ArrowTabNavigator._inner_target(b))
        self._arrow_nav = ArrowTabNavigator(nav_order, parent=self)

    def _update_cost_hint(self, text: str) -> None:
        s = (text or "").strip()
        if "+" in s:
            val = evaluate_cost_sum(s)
            if val > 0:
                self.cost_sum_lbl.setText(f"= {format_rub_int(val)}")
                self.cost_sum_lbl.setVisible(True)
                return
        self.cost_sum_lbl.setVisible(False)

    def _populate_master_combos(self) -> None:
        masters = list(self.config.get("masters") or ["Костя", "Дэн"])
        cur_m1 = self.master1_box.currentText() or str(self.config.get("current_master", "Костя"))
        cur_m2 = self.master2_box.currentText() or "—"

        self.master1_box.blockSignals(True)
        self.master1_box.clear()
        self.master1_box.addItems(masters)
        idx1 = self.master1_box.findText(cur_m1)
        self.master1_box.setCurrentIndex(idx1 if idx1 >= 0 else 0)
        self.master1_box.blockSignals(False)

        self.master2_box.blockSignals(True)
        self.master2_box.clear()
        self.master2_box.addItem("—", "")
        for m in masters:
            self.master2_box.addItem(m, m)
        idx2 = self.master2_box.findText(cur_m2)
        self.master2_box.setCurrentIndex(idx2 if idx2 >= 0 else 0)
        self.master2_box.blockSignals(False)

    def _rebuild_printer_works(self) -> None:
        works = list(self.config.get("printer_works") or ["ТО", "Диагностика", "Ремонт термоузла", "Прошивка"])
        brands = list(self.config.get("part_brands") or ["Ориг.", "CET", "Hi-Black"])
        raw_prices = self.config.get("printer_work_prices") or {}
        def_prices = {k: int((v or {}).get("price") or 0) for k, v in raw_prices.items() if isinstance(v, dict)}
        self.works_btn.set_works(works, default_prices=def_prices, brands=brands, keep_checked=True)

    def _sync_cost_from_works(self) -> None:
        _expr, p_sum, p_unk = self.works_btn.selected_cost_expression_and_sum()
        e_sum, e_unk, _e_cnt = extract_prices_from_work_text(self.work_extra_edit.text())
        grand = p_sum + e_sum
        has_unk = p_unk or e_unk
        if grand > 0 or has_unk:
            val_str = (str(grand) if grand > 0 else "") + ("+?" if has_unk else "")
            if val_str == "+?" or not val_str:
                val_str = "?"
            self.cost_edit.blockSignals(True)
            self.cost_edit.setText(val_str)
            self.cost_edit.blockSignals(False)
            self._update_cost_hint(val_str)

    def _emit_selection_summary(self) -> None:
        recs = self._selected_records()
        cnt = len(recs)
        total = sum(compute_printer_row_total(str(r.get("work") or ""), str(r.get("cost") or ""))[0] for r in recs)
        self.selection_summary_changed.emit(int(cnt), min(MAX_QT_SIGNAL_INT, max(0, int(total))))

    def _add_printer_work_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новая типовая работа", "Название работы по технике:")
        if ok and name.strip():
            clean = name.strip()
            self.config.add_unique_list_item("printer_works", clean)
            self._rebuild_printer_works()
            self.works_btn.check_by_name(clean)
            self.request_push_lists.emit()

    def reload_autocomplete(self) -> None:
        self.client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=True)
        self.device_box.set_items(self.cache_db.get_all_devices(by_frequency=True), keep_text=True)
        self._populate_master_combos()
        self._rebuild_printer_works()

    def refresh_sheet_combo(self) -> None:
        cur = self.sheet_combo.currentText()
        sheets = self.cache_db.get_printer_distinct_sheets(self.table_cfg["spreadsheet_id"])
        if self._is_local_test():
            if not sheets:
                sheets = [self.active_year]
        else:
            if self.active_year not in sheets:
                sheets = [self.active_year] + sheets
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        target = cur if cur else (sheets[0] if self._is_local_test() else self.active_year)
        idx = self.sheet_combo.findText(target)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)
        self._update_editable_state()

    def _on_sheet_changed(self, _sheet: str) -> None:
        self.cal_jump_btn.reset_label()
        self._update_editable_state()
        self.reload_table(scroll_to_bottom=True)

    def _update_editable_state(self) -> None:
        is_active = self._is_active_sheet_selected()
        self.form_card.setVisible(is_active)
        self.readonly_badge.setVisible(not is_active)
        self.btn_bill.setEnabled(is_active)
        self.btn_unbill.setEnabled(is_active)

    def _lookup_serial(self) -> None:
        sn = self.serial_edit.text().strip()
        if not sn:
            return
        hist = self.cache_db.find_printer_history_by_serial(sn, limit=15)
        if not hist:
            return
        last = hist[0]
        if last.get("client") and not self.client_box.text().strip():
            cl = str(last["client"])
            self.client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        if last.get("device") and not self.device_box.text().strip():
            self.device_box.setText(str(last["device"]))
        cnt_part = f" | Сч.: {last.get('counter')}" if last.get("counter") else ""
        self.status_message.emit(
            f"S/n {sn}: обращений {len(hist)}, посл. {last.get('date_str') or '—'} — "
            f"{last.get('device') or ''} — {last.get('work') or '—'}{cnt_part}"
        )

    def _submit_record(self) -> None:
        if not self._is_active_sheet_selected():
            return
        raw_client = self.client_box.text().strip()
        client = FL_DISPLAY if is_individual_client(raw_client) else raw_client
        receipt = self.receipt_edit.text().strip()
        device = self.device_box.text().strip()
        serial = self.serial_edit.text().strip()
        counter = self.counter_edit.text().strip()

        parts = self.works_btn.formatted_work_parts()
        extra = self.work_extra_edit.text().strip()
        if extra:
            parts.append(extra)
        work_text = ", ".join(parts)

        m1 = self.master1_box.currentText().strip() or str(self.config.get("current_master", "Костя"))
        m2 = str(self.master2_box.currentData() or "").strip()
        master_text = f"{m1}, {m2}" if (m2 and m2.lower() != m1.lower()) else m1

        date_str = datetime.now().strftime("%d.%m.%Y")
        work_time = ""
        cost = self.cost_edit.text().strip()
        if not cost:
            auto_tot, auto_unk = compute_printer_row_total(work_text, "")
            if auto_tot > 0:
                cost = str(auto_tot) + ("+?" if auto_unk else "")

        if not client:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (организацию, код а00... или «Физ. лицо»).")
            self.client_box.setFocus()
            return
        if not work_text:
            QMessageBox.warning(self, "Проверка", "Выберите типовую работу или опишите выполненную работу.")
            self.work_extra_edit.setFocus()
            return

        target_sheet = self._current_sheet_name()
        is_local = self._is_local_test()
        rec = {
            "file_id": self.table_cfg["spreadsheet_id"],
            "file_name": self.table_cfg["name"],
            "sheet_name": target_sheet,
            "client": client,
            "receipt": receipt,
            "device": device,
            "serial": serial,
            "counter": counter,
            "work": work_text,
            "date_str": date_str,
            "master": master_text,
            "work_time": work_time,
            "cost": cost,
            "comment": self.comment_edit.text().strip(),
        }
        local_id = self.cache_db.insert_local_printer_record(rec, pending=not is_local)
        self.cache_db.append_recovery_journal("printer", rec, action="add")
        if not is_local:
            self.cache_db.enqueue_op(
                op_type="add_printer_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=target_sheet,
                local_record_id=local_id,
                payload=rec,
            )
        self._push_undo({"action": "add", "record_id": local_id, "snapshot": dict(rec)})
        self._reset_after_add()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _reset_after_add(self) -> None:
        self.receipt_edit.clear()
        self.device_box.clear()
        self.serial_edit.clear()
        self.counter_edit.clear()
        self.works_btn.clear_selection()
        self.work_extra_edit.clear()
        self.master2_box.setCurrentIndex(0)
        self.cost_edit.clear()
        self.comment_edit.clear()
        self.device_box.setFocus()

    def reload_table(self, scroll_to_bottom: bool = False) -> None:
        sheet = self.sheet_combo.currentText() or self.active_year
        q = self.filter_edit.text().strip()
        total_in_sheet = self.cache_db.count_printer_sheet_records(self.table_cfg["spreadsheet_id"], sheet)
        limit = 0 if (q or (sheet == self.active_year and total_in_sheet <= 3000)) else self.ARCHIVE_VIEW_LIMIT

        vsb = self.table_view.verticalScrollBar()
        prev_scroll = vsb.value()
        prev_max = vsb.maximum()
        prev_raw_count = len(self.table_model.all_rows())
        near_tol = 45 if self.table_view.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel else 3
        was_at_bottom = (prev_max <= 0) or (prev_scroll >= prev_max - near_tol)

        prev_sel_ids = set()
        prev_cur_id = None
        prev_cur_col = 0
        sel_model = self.table_view.selectionModel()
        if not scroll_to_bottom and sel_model is not None:
            for idx in sel_model.selectedRows():
                rec = self.table_model.row_at(idx.row())
                if rec and rec.get("id") is not None:
                    prev_sel_ids.add(rec.get("id"))
            cur_idx = sel_model.currentIndex()
            if cur_idx.isValid():
                cur_rec = self.table_model.row_at(cur_idx.row())
                if cur_rec and cur_rec.get("id") is not None:
                    prev_cur_id = cur_rec.get("id")
                    prev_cur_col = cur_idx.column()

        rows = self.cache_db.get_printer_sheet_records(
            self.table_cfg["spreadsheet_id"],
            sheet,
            query=q,
            chronological=True,
            limit=limit,
        )
        self._custom_gap_rows.clear()
        self.table_model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.table_model.set_rows(rows)
        self._apply_row_heights()
        self.cal_jump_btn.set_available_dates([str(r.get("date_str") or "") for r in rows])

        auto_follow = was_at_bottom and (len(rows) > prev_raw_count or (not prev_sel_ids and prev_raw_count > 0))
        if (scroll_to_bottom or auto_follow) and rows:
            QTimer.singleShot(25, self.table_view.scrollToBottom)
        elif rows and (prev_sel_ids or prev_cur_id is not None):
            from PySide6.QtCore import QItemSelectionModel
            sm = self.table_view.selectionModel()
            if sm is not None:
                for r_i in range(self.table_model.rowCount()):
                    r_obj = self.table_model.row_at(r_i)
                    if not r_obj:
                        continue
                    rid = r_obj.get("id")
                    if rid in prev_sel_ids:
                        sm.select(
                            self.table_model.index(r_i, 0),
                            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                        )
                    if prev_cur_id is not None and rid == prev_cur_id:
                        sm.setCurrentIndex(
                            self.table_model.index(r_i, min(prev_cur_col, self.table_model.columnCount() - 1)),
                            QItemSelectionModel.SelectionFlag.NoUpdate,
                        )
            self.table_view.verticalScrollBar().setValue(prev_scroll)
        elif not scroll_to_bottom:
            self.table_view.verticalScrollBar().setValue(prev_scroll)

    def _on_calendar_date_selected(self, qdate: QDate) -> None:
        row_idx = self.table_model.find_first_row_for_qdate(qdate)
        if row_idx >= 0:
            model_idx = self.table_model.index(row_idx, 0)
            self.table_view.scrollTo(model_idx, QTableView.ScrollHint.PositionAtTop)
            self.table_view.selectRow(row_idx)
            self.table_view.setFocus()

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table_view.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [r for r in (self.table_model.row_at(i) for i in idxs) if r]

    def _on_row_double_click(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if rec:
            self._open_info_for(rec)

    def _open_selected_info(self) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице.")
            return
        self._open_info_for(recs[0])

    def _open_info_for(self, rec: Dict[str, Any]) -> None:
        fresh = self.cache_db.resolve_printer_record(
            record_id=int(rec.get("id") or 0),
            file_id=str(rec.get("file_id") or self.table_cfg["spreadsheet_id"]),
            sheet_name=str(rec.get("sheet_name") or self.sheet_combo.currentText() or self.active_year),
            row_num=int(rec.get("row_num") or 0),
        )
        target = fresh or dict(rec)
        can_edit = self._is_active_sheet_selected() and (self._is_local_test() or not bool(target.get("is_archive")))
        dlg = PrinterInfoDialog(target, self.config, self.cache_db, can_edit=can_edit, parent=self)
        dlg.show_serial_history_requested.connect(self.request_serial_history.emit)
        dlg.record_edited.connect(lambda upd, orig=dict(target): self._apply_record_edit(orig, upd))
        dlg.delete_requested.connect(lambda t: self._delete_records([t]))
        dlg.exec()

    def _apply_record_edit(self, original: Dict[str, Any], updated: Dict[str, Any], push_undo: bool = True) -> None:
        rec_id = int(updated.get("id") or original.get("id") or 0)
        file_id = str(updated.get("file_id") or original.get("file_id") or self.table_cfg["spreadsheet_id"])
        sheet_name = str(updated.get("sheet_name") or original.get("sheet_name") or self.active_year)
        row_num = int(updated.get("row_num") or original.get("row_num") or 0)
        if rec_id <= 0 and row_num < 2:
            return
        updated["file_id"] = file_id
        updated["sheet_name"] = sheet_name
        updated["row_num"] = row_num
        is_local = self._is_local_test()
        was_pending = bool(original.get("pending"))
        updated["pending"] = not is_local
        actual_id = self.cache_db.update_printer_record_local(rec_id, updated)
        if actual_id > 0:
            updated["id"] = actual_id
            rec_id = actual_id

        if not is_local:
            if not (was_pending and self.cache_db.update_pending_add_printer_payload(rec_id, updated)):
                edit_pl = dict(updated)
                edit_pl["expected"] = _make_printer_fingerprint(original)
                self.cache_db.enqueue_op(
                    op_type="edit_printer_record",
                    file_id=file_id,
                    file_name=self.table_cfg["name"],
                    sheet_name=sheet_name,
                    local_record_id=rec_id,
                    payload=edit_pl,
                )

        if push_undo:
            self._push_undo({"action": "edit", "record_id": rec_id, "previous": original})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()

    def _delete_records(self, recs: List[Dict[str, Any]]) -> None:
        if not self._is_active_sheet_selected() or not recs:
            return
        snaps = []
        for rec in sorted(recs, key=lambda r: int(r.get("row_num") or 0), reverse=True):
            rid = int(rec.get("id") or 0)
            if rid <= 0:
                continue
            snap = self.cache_db.delete_local_printer_record(rid)
            if snap:
                snaps.append(snap)
                self.cache_db.remove_pending_ops_for_record(rid)
                if (not self._is_local_test()) and (not snap.get("_was_offline_only")):
                    rn = int(snap.get("row_num") or 0)
                    if 2 <= rn < OFFLINE_ROW_BASE:
                        self.cache_db.enqueue_op(
                            op_type="delete_printer_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(snap.get("sheet_name") or self._current_sheet_name()),
                            local_record_id=rid,
                            payload={"row_num": rn, "expected": snap.get("_cloud_expected") or _make_printer_fingerprint(snap)},
                        )
        if snaps:
            self._push_undo({"action": "delete", "snapshots": list(reversed(snaps))})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()
            self.status_message.emit("Запись удалена (отмена — Ctrl+Z, или в Корзине 30 дн.)")

    def _push_undo(self, entry: Dict[str, Any]) -> None:
        self._undo_stack.append(entry)
        if len(self._undo_stack) > 25:
            self._undo_stack.pop(0)

    def _undo_last_action(self) -> None:
        if not self._is_active_sheet_selected() or not self._undo_stack:
            return
        entry = self._undo_stack.pop()
        act = entry.get("action")
        is_local = self._is_local_test()
        target_sheet = self._current_sheet_name()
        if act == "add":
            rid = int(entry.get("record_id") or 0)
            cur = self.cache_db.delete_local_printer_record(rid, skip_trash=True)
            if cur and not is_local:
                self.cache_db.remove_pending_ops_for_record(rid)
                rn = int(cur.get("row_num") or 0)
                if (not cur.get("_was_offline_only")) and 2 <= rn < OFFLINE_ROW_BASE:
                    self.cache_db.enqueue_op(
                        op_type="delete_printer_record",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=str(cur.get("sheet_name") or target_sheet),
                        local_record_id=rid,
                        payload={"row_num": rn, "expected": cur.get("_cloud_expected") or _make_printer_fingerprint(cur)},
                    )
        elif act == "delete":
            for snap in entry.get("snapshots") or []:
                restored = {k: v for k, v in snap.items() if not str(k).startswith("_")}
                restored["row_num"] = 0
                sh_name = str(restored.get("sheet_name") or target_sheet)
                restored["sheet_name"] = sh_name
                nid = self.cache_db.insert_local_printer_record(restored, pending=not is_local)
                if not is_local:
                    self.cache_db.enqueue_op(
                        op_type="add_printer_record",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=sh_name,
                        local_record_id=nid,
                        payload=restored,
                    )
        elif act == "edit":
            rid = int(entry.get("record_id") or 0)
            prev = dict(entry.get("previous") or {})
            if rid > 0 and prev:
                cur_live = self.cache_db.resolve_printer_record(record_id=rid)
                was_pending = bool(cur_live and cur_live.get("pending"))
                prev["pending"] = not is_local
                self.cache_db.update_printer_record_local(rid, prev)
                if not is_local:
                    if not (was_pending and self.cache_db.update_pending_add_printer_payload(rid, prev)):
                        undo_pl = dict(prev)
                        if cur_live:
                            undo_pl["row_num"] = int(cur_live.get("row_num") or prev.get("row_num") or 0)
                            undo_pl["expected"] = _make_printer_fingerprint(cur_live)
                        self.cache_db.enqueue_op(
                            op_type="edit_printer_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(prev.get("sheet_name") or target_sheet),
                            local_record_id=rid,
                            payload=undo_pl,
                        )
        elif act == "bill":
            prev_states = entry.get("previous") or []
            for billed_val in (True, False):
                ids = [int(x["id"]) for x in prev_states if bool(x["billed"]) is billed_val]
                rnums = [
                    int(x["row_num"])
                    for x in prev_states
                    if bool(x["billed"]) is billed_val and 2 <= int(x["row_num"]) < OFFLINE_ROW_BASE
                ]
                if ids:
                    self.cache_db.set_printer_records_billed_local(ids, billed_val)
                    if not is_local:
                        self.cache_db.enqueue_op(
                            op_type="set_printer_billed",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=target_sheet,
                            local_record_id=0,
                            payload={"billed": billed_val, "record_ids": ids, "row_nums": rnums},
                        )
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit("Последнее действие отменено (Ctrl+Z)")

    def _copy_selected_rows(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        self._clipboard_records = [dict(r) for r in recs]
        lines = [
            "\t".join(
                [
                    str(r.get("client") or ""),
                    str(r.get("device") or ""),
                    str(r.get("serial") or ""),
                    str(r.get("counter") or ""),
                    str(r.get("work") or ""),
                    str(r.get("master") or ""),
                    str(r.get("date_str") or ""),
                    str(r.get("cost") or ""),
                ]
            )
            for r in recs
        ]
        QApplication.clipboard().setText("\n".join(lines))
        self.status_message.emit(f"Скопировано строк: {len(recs)}")

    def _insert_cloned_records(self, source_records: List[Dict[str, Any]], hint: str) -> None:
        if not self._is_active_sheet_selected() or not source_records:
            return
        today = datetime.now().strftime("%d.%m.%Y")
        master = self.master1_box.currentText().strip() or str(self.config.get("current_master", "Костя"))
        target_sheet = self._current_sheet_name()
        is_local = self._is_local_test()
        for src in source_records:
            rec = {
                "file_id": self.table_cfg["spreadsheet_id"],
                "file_name": self.table_cfg["name"],
                "sheet_name": target_sheet,
                "client": src.get("client", ""),
                "receipt": src.get("receipt", ""),
                "device": src.get("device", ""),
                "serial": "",
                "counter": "",
                "work": src.get("work", ""),
                "date_str": today,
                "master": src.get("master") or master,
                "work_time": src.get("work_time", ""),
                "cost": src.get("cost", ""),
                "comment": "",
            }
            nid = self.cache_db.insert_local_printer_record(rec, pending=not is_local)
            self.cache_db.append_recovery_journal("printer", rec, action="clone")
            if not is_local:
                self.cache_db.enqueue_op(
                    op_type="add_printer_record",
                    file_id=self.table_cfg["spreadsheet_id"],
                    file_name=self.table_cfg["name"],
                    sheet_name=target_sheet,
                    local_record_id=nid,
                    payload=rec,
                )
            self._push_undo({"action": "add", "record_id": nid, "snapshot": rec})
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit(hint)

    def _ctrl_d_duplicate(self) -> None:
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            last = self.table_model.last_data_row()
            if not last:
                return
            recs = [last]
        self._insert_cloned_records(recs[:1], "Запись продублирована вниз (Ctrl+D) с пустым S/n")

    def _duplicate_to_form(self) -> None:
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            return
        r = recs[-1]
        cl = str(r.get("client") or "")
        self.client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        self.receipt_edit.setText(str(r.get("receipt") or ""))
        self.device_box.setText(str(r.get("device") or ""))
        self.serial_edit.clear()
        self.counter_edit.clear()
        self.works_btn.clear_selection()
        self.work_extra_edit.setText(str(r.get("work") or ""))
        self.cost_edit.setText(str(r.get("cost") or ""))
        self.comment_edit.setText(str(r.get("comment") or ""))
        self.serial_edit.setFocus()
        self.status_message.emit("Подставлено в форму (Ctrl+P): введите S/n и счётчик")

    def _show_context_menu(self, pos: QPoint) -> None:
        index = self.table_view.indexAt(pos)
        if index.isValid():
            sm = self.table_view.selectionModel()
            sel_rows = {i.row() for i in sm.selectedRows()} if sm else set()
            if index.row() not in sel_rows:
                self.table_view.selectRow(index.row())
        recs = self._selected_records()
        is_active = self._is_active_sheet_selected()

        menu = QMenu(self)
        if is_active:
            a_dup = QAction("Дублировать вниз (Ctrl+D)", menu)
            a_dup.setEnabled(bool(recs) or self.table_model.last_data_row() is not None)
            a_dup.triggered.connect(self._ctrl_d_duplicate)
            menu.addAction(a_dup)

            a_pf = QAction("Подставить в форму (Ctrl+P)", menu)
            a_pf.setEnabled(bool(recs))
            a_pf.triggered.connect(self._duplicate_to_form)
            menu.addAction(a_pf)
            menu.addSeparator()

            a_copy = QAction("Копировать (Ctrl+C)", menu)
            a_copy.setEnabled(bool(recs))
            a_copy.triggered.connect(self._copy_selected_rows)
            menu.addAction(a_copy)

            a_paste = QAction("Вставить (Ctrl+V)", menu)
            a_paste.setEnabled(bool(self._clipboard_records))
            a_paste.triggered.connect(lambda: self._insert_cloned_records(self._clipboard_records, "Вставлено (Ctrl+V)"))
            menu.addAction(a_paste)
            menu.addSeparator()

            a_bill = QAction("Счёт (закрасить весь блок клиента)", menu)
            a_bill.setEnabled(bool(recs))
            a_bill.triggered.connect(lambda: self._mark_selected_billed(True))
            menu.addAction(a_bill)

            a_unbill = QAction("Снять счёт (весь блок клиента)", menu)
            a_unbill.setEnabled(bool(recs))
            a_unbill.triggered.connect(lambda: self._mark_selected_billed(False))
            menu.addAction(a_unbill)
            menu.addSeparator()

            a_info = QAction("ℹ Инфо / Редактировать", menu)
            a_info.setEnabled(bool(recs))
            a_info.triggered.connect(self._open_selected_info)
            menu.addAction(a_info)

            a_del = QAction("Удалить выделенные", menu)
            a_del.setEnabled(bool(recs))
            a_del.triggered.connect(self._confirm_delete_selected)
            menu.addAction(a_del)
        else:
            a_copy = QAction("Копировать (Ctrl+C)", menu)
            a_copy.setEnabled(bool(recs))
            a_copy.triggered.connect(self._copy_selected_rows)
            menu.addAction(a_copy)

            a_info = QAction("ℹ Инфо (только просмотр)", menu)
            a_info.setEnabled(bool(recs))
            a_info.triggered.connect(self._open_selected_info)
            menu.addAction(a_info)

        if recs:
            menu.addSeparator()
            cur_marks = self.cache_db.get_unfinished_tech_marks()
            sel_keys = [
                make_tech_mark_key(
                    "printers",
                    str(r.get("file_id") or self.table_cfg["spreadsheet_id"]),
                    str(r.get("sheet_name") or self.sheet_combo.currentText() or self.active_year),
                    int(r.get("row_num") or 0),
                )
                for r in recs
            ]
            sel_keys = [k for k in sel_keys if k]
            if sel_keys:
                all_marked = all(k in cur_marks for k in sel_keys)
                any_marked = any(k in cur_marks for k in sel_keys)
                if not all_marked:
                    a_unfin = QAction("● Отметить: вопрос не закрыт", menu)
                    a_unfin.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_unfinished_marks(ks, True))
                    menu.addAction(a_unfin)
                if any_marked:
                    a_close = QAction("✓ Закрыть вопрос (снять отметку)", menu)
                    a_close.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_unfinished_marks(ks, False))
                    menu.addAction(a_close)

        menu.exec(self.table_view.viewport().mapToGlobal(pos))

    def refresh_unfinished_marks(self) -> None:
        self.table_model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())

    def _set_unfinished_marks(self, keys: List[str], marked: bool) -> None:
        if not keys:
            return
        payload = self.cache_db.set_unfinished_tech_marks(keys, marked)
        self.table_model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.unfinished_marks_changed.emit(payload)
        self.status_message.emit(
            "Отмечено как незакрытый вопрос" if marked else "Отметка незакрытого вопроса снята"
        )

    def _confirm_delete_selected(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        msg = (
            f"Удалить выбранную запись ({recs[0].get('device') or recs[0].get('client')})?"
            if len(recs) == 1
            else f"Удалить выделенные записи ({len(recs)} шт.)?"
        )
        if QMessageBox.question(
            self, "Удаление", msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes:
            self._delete_records(recs)

    def _should_handle_ctrl_action(self, action_code: str, focus_w: QWidget) -> bool:
        if not action_code:
            return False
        in_text = isinstance(focus_w, (QLineEdit, QAbstractSpinBox))
        if action_code in ("c", "v"):
            return not in_text
        if action_code == "z":
            if isinstance(focus_w, QLineEdit) and focus_w.isUndoAvailable() and focus_w.text():
                return False
            return True
        return True

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            if not self.isVisible() or not isinstance(obj, QWidget):
                return super().eventFilter(obj, event)
            if obj is not QApplication.focusWidget():
                return super().eventFilter(obj, event)
            if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
                return super().eventFilter(obj, event)
            win = self.window()
            if win is None or not win.isActiveWindow() or (obj is not self and not self.isAncestorOf(obj)):
                return super().eventFilter(obj, event)
            mods = event.modifiers()
            if (mods & Qt.KeyboardModifier.ControlModifier) and not (mods & Qt.KeyboardModifier.AltModifier):
                code = resolve_ctrl_shortcut_key(
                    event.nativeVirtualKey(), event.nativeScanCode(), event.key(), event.text()
                )
                if self._should_handle_ctrl_action(code, obj):
                    if etype == QEvent.Type.ShortcutOverride:
                        event.accept()
                        return True
                    if code == "d":
                        self._ctrl_d_duplicate()
                    elif code == "p":
                        self._duplicate_to_form()
                    elif code == "c":
                        self._copy_selected_rows()
                    elif code == "v":
                        self._insert_cloned_records(self._clipboard_records, "Вставлено (Ctrl+V)")
                    elif code == "z":
                        self._undo_last_action()
                    return True
        return super().eventFilter(obj, event)

    def _open_table_settings(self) -> None:
        dlg = TableSettingsDialog(
            headers=self.table_model.HEADERS,
            current_prefs=self._table_prefs,
            is_search=False,
            parent=self,
        )
        dlg.prefs_changed.connect(self._on_prefs_live)
        dlg.exec()

    def _on_prefs_live(self, prefs: Dict[str, Any]) -> None:
        self.config.set_table_prefs("printers", prefs)
        self.apply_table_prefs(prefs)

    def apply_table_prefs(self, prefs: Dict[str, Any]) -> None:
        self._table_prefs = dict(prefs)
        col_count = len(self.table_model.HEADERS)
        self.table_model.set_prefs(self._table_prefs)
        self.table_delegate.set_prefs(self._table_prefs, total_cols=col_count)
        self.table_view.setWordWrap(bool(prefs.get("word_wrap", False)))

        hdr = self.table_view.horizontalHeader()
        hdr.setProperty("_restoring_widths", True)
        try:
            stretch_on = bool(prefs.get("stretch_to_window", False))
            for c in range(col_count):
                if stretch_on and c == 5:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
                else:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            if not stretch_on:
                saved = self.config.get_column_widths(self._col_widths_key)
                if len(saved) == col_count:
                    for c, w in enumerate(saved):
                        hdr.resizeSection(c, max(30, int(w)))
            hidden = set(int(c) for c in (prefs.get("hidden_columns") or []))
            for c in range(col_count):
                self.table_view.setColumnHidden(c, c in hidden)
        finally:
            hdr.setProperty("_restoring_widths", False)

        self._apply_row_heights()
        self.table_view.viewport().update()

    def _apply_row_heights(self) -> None:
        base = DENSITY_ROW_HEIGHT.get(str(self._table_prefs.get("density", "normal")), 29)
        scale = max(0.85, min(1.4, float(self._table_prefs.get("scale_pct", 100)) / 100.0))
        row_h = max(22, int(round(base * scale)))
        if self._table_prefs.get("word_wrap", False):
            row_h = max(row_h, int(round(row_h * 1.25)))
        hdr_h = max(25, int(round(27 * scale)))

        vh = self.table_view.verticalHeader()
        vh.setDefaultSectionSize(row_h)

        self.table_view.clearSpans()
        col_cnt = self.table_model.columnCount()
        hidden = set(int(c) for c in (self._table_prefs.get("hidden_columns") or []))
        vis_cols = [c for c in range(col_cnt) if c not in hidden]
        first_vis = vis_cols[0] if vis_cols else 0
        span_len = max(1, col_cnt - first_vis)

        row_cnt = self.table_model.rowCount()
        new_hdr_rows = {r for r in range(row_cnt) if self.table_model.is_day_header_row(r)}
        for r in self._custom_gap_rows - new_hdr_rows:
            if r < row_cnt:
                self.table_view.setRowHeight(r, row_h)
        for r in new_hdr_rows:
            self.table_view.setSpan(r, first_vis, 1, span_len)
            self.table_view.setRowHeight(r, hdr_h)
        self._custom_gap_rows = new_hdr_rows

    def flush_ui_state(self) -> None:
        hdr = self.table_view.horizontalHeader()
        fn = getattr(hdr, "_flush_column_widths", None)
        if callable(fn):
            fn()

    def _mark_selected_billed(self, billed: bool) -> None:
        if not self._is_active_sheet_selected():
            return
        sel = self.table_view.selectionModel()
        if not sel:
            return
        selected_indices = sorted({idx.row() for idx in sel.selectedRows()})
        if not selected_indices:
            QMessageBox.information(self, "Счёт", "Выделите одну или несколько строк в таблице.")
            return

        expanded_rows = set()
        for r_idx in selected_indices:
            for batch_r in self.table_model.client_batch_row_indices(r_idx):
                expanded_rows.add(batch_r)
        recs = [r for r in (self.table_model.row_at(i) for i in sorted(expanded_rows)) if r]
        if not recs:
            return

        sheet = self._current_sheet_name()
        is_local = self._is_local_test()
        prev_states = [
            {"id": int(r["id"]), "row_num": int(r.get("row_num") or 0), "billed": bool(r.get("billed"))}
            for r in recs
            if r.get("id")
        ]
        rec_ids = [x["id"] for x in prev_states]
        row_nums = [int(r["row_num"]) for r in recs if 2 <= int(r.get("row_num") or 0) < 1_000_000 and not r.get("pending")]
        row_fps = {
            str(int(r["row_num"])): {
                "client": str(r.get("client") or "").strip(),
                "device": str(r.get("device") or "").strip(),
                "serial": str(r.get("serial") or "").strip(),
                "date_str": normalize_date_str(str(r.get("date_str") or "")),
            }
            for r in recs
            if 2 <= int(r.get("row_num") or 0) < 1_000_000 and not r.get("pending")
        }

        self.cache_db.set_printer_records_billed_local(rec_ids, billed)
        if not is_local:
            self.cache_db.enqueue_op(
                op_type="set_printer_billed",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=sheet,
                local_record_id=0,
                payload={"billed": billed, "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps},
            )
        self._push_undo({"action": "bill", "previous": prev_states})
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _open_print_dialog(self) -> None:
        rows = self._selected_records()
        if not rows:
            rows = self.table_model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        sheet = self.sheet_combo.currentText() or self.active_year
        dlg = PrinterPrintPreviewDialog(rows, title=f"Журнал техники — лист {sheet}", parent=self)
        dlg.exec()


class PrintersSearchTab(QWidget):
    """Unified Equipment Search Tab («Поиск: Техника»: Принтеры + Компьютеры)."""

    record_edited = Signal(dict)
    record_deleted = Signal(dict)
    computer_record_edited = Signal(dict)
    computer_record_deleted = Signal(dict)
    status_message = Signal(str)
    unfinished_marks_changed = Signal(dict)
    selection_summary_changed = Signal(int, int)

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._prefs: Dict[str, Any] = config.get_table_prefs("search_printers", is_search=True)
        self._custom_gap_rows = set()
        tc = config.get_tab_theme("search_printers", default_theme="sky")
        self._palette_cfg: Dict[str, str] = get_theme_palette(tc["theme"], tc["custom_color"])

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(180)
        self._debounce.timeout.connect(self.run_search)

        if "8" not in (self._prefs.get("alignments") or {}):
            aln = dict(self._prefs.get("alignments") or {})
            aln["8"] = "right"
            self._prefs["alignments"] = aln
        self._initial_loaded: bool = False
        self._build_ui()
        self.apply_prefs(self._prefs)

    def ensure_loaded(self) -> None:
        if self._initial_loaded:
            return
        self._initial_loaded = True
        self.refresh_filters()
        self.run_search()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._initial_loaded:
            self.ensure_loaded()

    def _build_ui(self) -> None:
        self.setObjectName("PrintersSearchPage")
        self.setStyleSheet(
            f"""
            QWidget#PrintersSearchPage {{ background-color: {self._palette_cfg['bg']}; }}
            QTableView#PrintersSearchTable {{
                background-color: {self._palette_cfg['bg']};
                border: none;
                selection-background-color: {self._palette_cfg['selection']};
                selection-color: {self._palette_cfg['selection_text']};
            }}
            QTableView#PrintersSearchTable QHeaderView {{
                background-color: transparent;
                border: none;
            }}
            QTableView#PrintersSearchTable QHeaderView::section {{
                background-color: {self._palette_cfg['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {self._palette_cfg['header_sep']};
            }}
            QTableView#PrintersSearchTable QHeaderView::section:first {{
                border-top-left-radius: 5px;
            }}
            QTableView#PrintersSearchTable QHeaderView::section:last {{
                border-top-right-radius: 5px;
                border-right: none;
            }}
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(6)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText(
            "Поиск по всей технике (Принтеры + Компьютеры): S/n, клиент, квитанция а00..., модель, работа или дата..."
        )
        self.search_edit.textChanged.connect(lambda _: self._debounce.start())

        self.source_combo = UnifiedSelectBox(min_width=96, accent_hex="#2874A6")
        self.source_combo.addItem("Вся техника", "all")
        self.source_combo.addItem("Принтеры", "printers")
        self.source_combo.addItem("Компьютеры", "computers")
        self.source_combo.currentIndexChanged.connect(self.run_search)

        self.sheet_combo = UnifiedSelectBox(min_width=88, accent_hex="#2874A6")
        self.sheet_combo.currentIndexChanged.connect(self.run_search)

        self.master_combo = UnifiedSelectBox(min_width=92, accent_hex="#2874A6")
        self.master_combo.currentIndexChanged.connect(self.run_search)

        btn_info = QPushButton("ℹ Инфо")
        btn_info.setFixedHeight(28)
        btn_info.clicked.connect(self._open_selected_info)

        btn_print = QPushButton("Печать / PDF")
        btn_print.setFixedHeight(28)
        btn_print.clicked.connect(self._print_results)

        row.addWidget(self.search_edit, 1)
        row.addWidget(self.source_combo)
        row.addWidget(QLabel("Лист:"))
        row.addWidget(self.sheet_combo)
        row.addWidget(QLabel("Мастер:"))
        row.addWidget(self.master_combo)
        self.chk_only_comments = QCheckBox("")
        self.chk_only_comments.setFixedHeight(28)
        self.chk_only_comments.setIcon(make_alert_icon(16))
        self.chk_only_comments.setIconSize(QSize(16, 16))
        self.chk_only_comments.setToolTip("Показать только записи с комментарием (!)")
        self.chk_only_comments.toggled.connect(self.run_search)
        row.addWidget(self.chk_only_comments)
        self.btn_table_settings = make_toolbar_gear_button(self)
        self.btn_table_settings.clicked.connect(self._open_settings)

        row.addWidget(btn_info)
        row.addWidget(btn_print)
        row.addWidget(self.btn_table_settings)
        lay.addLayout(row)

        self.model = PrintersTableModel(self._prefs, show_sheet_col=True, parent=self)
        self.table = QTableView()
        self.table.setObjectName("PrintersSearchTable")
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)

        self.delegate = WorkCellAccentDelegate(
            client_col=1,
            cart_col=3,
            wear_col=-1,
            palette_cfg=self._palette_cfg,
            prefs=self._prefs,
            parent=self.table,
            vertical_lines=True,
            work_price_col=6,
            unfinished_work_col=6,
        )
        self.table.setItemDelegate(self.delegate)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_search_context_menu)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._emit_selection_summary())

        setup_persistent_header(
            self.table.horizontalHeader(),
            self.config,
            table_key="search_printers_table_v3",
            default_widths=[76, 160, 88, 165, 112, 68, 295, 92, 102],
        )

        lay.addWidget(self.table, 1)

    def refresh_filters(self) -> None:
        cur_sh = self.sheet_combo.currentData()
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItem("Все листы", "")
        seen_sh = set()
        for s in list(self.cache_db.get_printer_distinct_sheets()) + list(self.cache_db.get_computer_distinct_sheets()):
            if s and s not in seen_sh:
                seen_sh.add(s)
                self.sheet_combo.addItem(s, s)
        idx = self.sheet_combo.findData(cur_sh)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)

        cur_m = self.master_combo.currentData()
        self.master_combo.blockSignals(True)
        self.master_combo.clear()
        self.master_combo.addItem("Все мастера", "")
        seen_m = set()
        for m in list(self.config.get("masters") or []) + list(self.config.get("external_masters") or []):
            if m and m not in seen_m:
                seen_m.add(m)
                self.master_combo.addItem(m, m)
        idx_m = self.master_combo.findData(cur_m)
        self.master_combo.setCurrentIndex(idx_m if idx_m >= 0 else 0)
        self.master_combo.blockSignals(False)

    def search_serial(self, serial: str) -> None:
        self.ensure_loaded()
        self.source_combo.setCurrentIndex(0)
        self.sheet_combo.setCurrentIndex(0)
        self.master_combo.setCurrentIndex(0)
        self.chk_only_comments.setChecked(False)
        self.search_edit.setText(serial)
        self.run_search()

    def run_search(self) -> None:
        src = str(self.source_combo.currentData() or "all")
        q = self.search_edit.text()
        sh = str(self.sheet_combo.currentData() or "")
        mf = str(self.master_combo.currentData() or "")
        only_c = self.chk_only_comments.isChecked()

        merged: List[Dict[str, Any]] = []
        total = 0

        if src in ("all", "printers"):
            p_rows, p_tot = self.cache_db.search_printer_records(
                query=q, sheet_name=sh, master_filter=mf, only_comments=only_c, limit=1200
            )
            total += p_tot
            for r in p_rows:
                rr = dict(r)
                rr["_source"] = "printers"
                merged.append(rr)

        if src in ("all", "computers"):
            c_rows, c_tot = self.cache_db.search_computer_records(
                query=q, sheet_name=sh, master_filter=mf, only_comments=only_c, limit=1200
            )
            total += c_tot
            for r in c_rows:
                rr = dict(r)
                rr["_source"] = "computers"
                rr["_orig_sheet_name"] = str(r.get("sheet_name") or "")
                rr["sheet_name"] = f"ПК · {r.get('sheet_name') or 'Компьютеры'}"
                rr["counter"] = str(r.get("dev_type") or "ПК")
                em = str(r.get("ext_master") or "").strip()
                ep = max(0, int(r.get("ext_payout") or 0))
                if em:
                    m_base = str(r.get("master") or "").strip()
                    p_tag = f" (−{ep}₽)" if ep > 0 else ""
                    rr["master"] = f"{m_base} + {em}{p_tag}" if m_base else f"{em}{p_tag}"
                if not str(rr.get("cost") or "").strip() and int(r.get("total_rub") or 0) > 0:
                    rr["cost"] = str(int(r["total_rub"]))
                merged.append(rr)

        if src == "all" and merged:
            _cutoff_dt = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")

            def _safe_search_date_key(rec_item: Dict[str, Any]):
                ds = str(rec_item.get("date_str") or "").strip()
                k = date_sort_key(ds)
                iso = ""
                if isinstance(k, tuple) and len(k) == 3:
                    y_i, m_i, d_i = int(k[0] or 0), int(k[1] or 0), int(k[2] or 0)
                    if 2000 <= y_i <= 2100 and 1 <= m_i <= 12 and 1 <= d_i <= 31:
                        iso = f"{y_i:04d}-{m_i:02d}-{d_i:02d}"
                elif isinstance(k, str) and len(k) == 10 and k[4] == "-" and k[7] == "-":
                    iso = k
                if not iso or iso > _cutoff_dt:
                    iso = "0000-00-00"
                return (iso, int(rec_item.get("row_num") or 0), int(rec_item.get("id") or 0))

            merged.sort(key=_safe_search_date_key)
            if len(merged) > 1500:
                merged = merged[-1500:]

        self._custom_gap_rows.clear()
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.model.set_rows(merged)
        self._apply_row_heights()
        if merged:
            QTimer.singleShot(25, self.table.scrollToBottom)
        scope_lbl = {"all": "Техника (Принтеры + ПК)", "printers": "Принтеры", "computers": "Компьютеры"}.get(src, "Техника")
        if total > len(merged):
            self.status_message.emit(
                f"{scope_lbl}: показано последних {len(merged)} из {total:,} найденных".replace(",", " ")
            )
        else:
            self.status_message.emit(f"{scope_lbl}: найдено записей {total:,}".replace(",", " "))

    def _emit_selection_summary(self) -> None:
        recs = self._selected_records()
        cnt = len(recs)
        total = sum(compute_printer_row_total(str(r.get("work") or ""), str(r.get("cost") or ""))[0] for r in recs)
        self.selection_summary_changed.emit(int(cnt), min(MAX_QT_SIGNAL_INT, max(0, int(total))))

    def apply_palette(self, palette_cfg: Dict[str, str]) -> None:
        self._palette_cfg = dict(palette_cfg)
        self.delegate.palette_cfg = self._palette_cfg
        self.setStyleSheet(
            f"""
            PrintersSearchTab {{ background-color: {self._palette_cfg['bg']}; }}
            QTableView#PrintersSearchTable {{
                background-color: {self._palette_cfg['bg']};
                border: none;
                selection-background-color: {self._palette_cfg['selection']};
                selection-color: {self._palette_cfg['selection_text']};
            }}
            QTableView#PrintersSearchTable QHeaderView {{ background-color: transparent; border: none; }}
            QTableView#PrintersSearchTable QHeaderView::section {{
                background-color: {self._palette_cfg['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {self._palette_cfg['header_sep']};
            }}
            QTableView#PrintersSearchTable QHeaderView::section:first {{ border-top-left-radius: 5px; }}
            QTableView#PrintersSearchTable QHeaderView::section:last {{ border-top-right-radius: 5px; border-right: none; }}
            """
        )
        self.table.viewport().update()

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [r for r in (self.model.row_at(i) for i in idxs) if r]

    def refresh_unfinished_marks(self) -> None:
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())

    def _show_search_context_menu(self, pos: QPoint) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid() or self.model.is_day_header_row(index.row()):
            return
        sm = self.table.selectionModel()
        sel_rows = {i.row() for i in sm.selectedRows()} if sm else set()
        if index.row() not in sel_rows:
            self.table.selectRow(index.row())
        recs = self._selected_records()
        if not recs:
            return
        sel_keys = [self.model._record_mark_key(r) for r in recs]
        sel_keys = [k for k in sel_keys if k]
        if not sel_keys:
            return
        cur_marks = self.cache_db.get_unfinished_tech_marks()
        all_marked = all(k in cur_marks for k in sel_keys)
        any_marked = any(k in cur_marks for k in sel_keys)
        menu = QMenu(self)
        if not all_marked:
            a_unfin = QAction("● Отметить: вопрос не закрыт", menu)
            a_unfin.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_search_unfinished_marks(ks, True))
            menu.addAction(a_unfin)
        if any_marked:
            a_close = QAction("✓ Закрыть вопрос (снять отметку)", menu)
            a_close.triggered.connect(lambda _chk=False, ks=sel_keys: self._set_search_unfinished_marks(ks, False))
            menu.addAction(a_close)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _set_search_unfinished_marks(self, keys: List[str], marked: bool) -> None:
        payload = self.cache_db.set_unfinished_tech_marks(keys, marked)
        self.model.set_unfinished_marks(self.cache_db.get_unfinished_tech_marks())
        self.unfinished_marks_changed.emit(payload)
        self.status_message.emit(
            "Отмечено как незакрытый вопрос" if marked else "Отметка незакрытого вопроса снята"
        )

    def _on_double_click(self, index: QModelIndex) -> None:
        rec = self.model.row_at(index.row())
        if rec:
            self._open_info_for(rec)

    def _open_selected_info(self) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице поиска техники.")
            return
        self._open_info_for(recs[0])

    def _open_info_for(self, rec: Dict[str, Any]) -> None:
        can_edit = not bool(rec.get("is_archive"))
        if rec.get("_source") == "computers":
            from app.computers_tab import ComputerInfoDialog
            clean_rec = self.cache_db.get_computer_record_by_id(int(rec.get("id") or 0)) or dict(rec)
            if rec.get("_orig_sheet_name"):
                clean_rec["sheet_name"] = rec["_orig_sheet_name"]
            dlg = ComputerInfoDialog(clean_rec, self.config, self.cache_db, can_edit=can_edit, parent=self)
            dlg.show_serial_history_requested.connect(self.search_serial)
            dlg.record_edited.connect(self.computer_record_edited.emit)
            dlg.delete_requested.connect(self.computer_record_deleted.emit)
            dlg.exec()
            return
        dlg = PrinterInfoDialog(rec, self.config, self.cache_db, can_edit=can_edit, parent=self)
        dlg.show_serial_history_requested.connect(self.search_serial)
        dlg.record_edited.connect(self.record_edited.emit)
        dlg.delete_requested.connect(self.record_deleted.emit)
        dlg.exec()

    def _print_results(self) -> None:
        rows = self._selected_records()
        if not rows:
            rows = self.model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        dlg = PrinterPrintPreviewDialog(rows, title="Поиск по технике и принтерам", parent=self)
        dlg.exec()

    def _open_settings(self) -> None:
        dlg = TableSettingsDialog(
            headers=self.model.HEADERS,
            current_prefs=self._prefs,
            is_search=True,
            parent=self,
        )
        dlg.prefs_changed.connect(self._on_prefs_live)
        dlg.exec()

    def _on_prefs_live(self, prefs: Dict[str, Any]) -> None:
        self.config.set_table_prefs("search_printers", prefs)
        self.apply_prefs(prefs)

    def apply_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = dict(prefs)
        col_count = len(self.model.HEADERS)
        self.model.set_prefs(self._prefs)
        self.delegate.set_prefs(self._prefs, total_cols=col_count)
        self.table.setWordWrap(bool(prefs.get("word_wrap", False)))

        hdr = self.table.horizontalHeader()
        hdr.setProperty("_restoring_widths", True)
        try:
            stretch_on = bool(prefs.get("stretch_to_window", False))
            for c in range(col_count):
                if stretch_on and c == 5:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
                else:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            if not stretch_on:
                saved = self.config.get_column_widths("search_printers_table_v3")
                if len(saved) == col_count:
                    for c, w in enumerate(saved):
                        hdr.resizeSection(c, max(30, int(w)))
            hidden = set(int(c) for c in (prefs.get("hidden_columns") or []))
            for c in range(col_count):
                self.table.setColumnHidden(c, c in hidden)
        finally:
            hdr.setProperty("_restoring_widths", False)

        self._apply_row_heights()
        self.table.viewport().update()

    def _apply_row_heights(self) -> None:
        base = DENSITY_ROW_HEIGHT.get(str(self._prefs.get("density", "normal")), 29)
        scale = max(0.85, min(1.4, float(self._prefs.get("scale_pct", 100)) / 100.0))
        row_h = max(22, int(round(base * scale)))
        if self._prefs.get("word_wrap", False):
            row_h = max(row_h, int(round(row_h * 1.25)))
        hdr_h = max(25, int(round(27 * scale)))

        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.table.clearSpans()
        col_cnt = self.model.columnCount()
        hidden = set(int(c) for c in (self._prefs.get("hidden_columns") or []))
        vis_cols = [c for c in range(col_cnt) if c not in hidden]
        first_vis = vis_cols[0] if vis_cols else 0
        span_len = max(1, col_cnt - first_vis)

        row_cnt = self.model.rowCount()
        new_hdr_rows = {r for r in range(row_cnt) if self.model.is_day_header_row(r)}
        for r in self._custom_gap_rows - new_hdr_rows:
            if r < row_cnt:
                self.table.setRowHeight(r, row_h)
        for r in new_hdr_rows:
            self.table.setSpan(r, first_vis, 1, span_len)
            self.table.setRowHeight(r, hdr_h)
        self._custom_gap_rows = new_hdr_rows

    def flush_ui_state(self) -> None:
        fn = getattr(self.table.horizontalHeader(), "_flush_column_widths", None)
        if callable(fn):
            fn()
