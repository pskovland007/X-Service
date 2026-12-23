from datetime import datetime
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QMarginsF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPageLayout, QPainter, QPen, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.client_report import ClientReportWidget
from app.config import AppConfig
from app.reports_logic import (
    MONTH_NAMES_RU,
    available_report_years,
    build_computer_report_print_html,
    build_printer_report_print_html,
    build_report_print_html,
    compute_cartridge_report,
    compute_computer_report,
    compute_printer_report,
    filter_out_migrated_computer_records,
)
from app.yearly_highlights import (
    WEEKDAY_SHORT_RU,
    build_yearly_highlights_print_html,
    compute_cartridge_yearly_highlights,
    compute_printer_yearly_highlights,
    inject_html_before_body_end,
)
from app.widgets import UnifiedSelectBox


class _VerticalBarChart(QWidget):
    """Crisp vector QPainter column chart (monthly or daily dynamics) — zero external dependencies."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: List[Dict[str, Any]] = []
        self._title: str = ""
        self._empty_text: str = "За выбранный период записей не было"
        self.setMinimumHeight(205)

    def set_data(
        self,
        items: List[Dict[str, Any]],
        title: str = "",
        empty_text: str = "За выбранный период записей не было",
    ) -> None:
        self._items = list(items or [])
        self._title = title
        self._empty_text = empty_text
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p.fillRect(QRectF(0, 0, w, h), QColor("#FFFFFF"))

        pad_l, pad_r, pad_t, pad_b = 34.0, 14.0, 30.0, 28.0
        chart_w = max(40.0, w - pad_l - pad_r)
        chart_h = max(40.0, h - pad_t - pad_b)

        f_title = QFont("Segoe UI", 9)
        f_title.setBold(True)
        p.setFont(f_title)
        p.setPen(QColor("#145A32"))
        p.drawText(QRectF(10, 4, w * 0.65, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

        f_leg = QFont("Segoe UI", 8)
        p.setFont(f_leg)
        leg_x = w - 195.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#2E9E5B"))
        p.drawRoundedRect(QRectF(leg_x, 9, 10, 10), 2, 2)
        p.setPen(QColor("#34495E"))
        p.drawText(QRectF(leg_x + 14, 4, 78, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Всего")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#3498DB"))
        p.drawRoundedRect(QRectF(leg_x + 86, 9, 10, 10), 2, 2)
        p.setPen(QColor("#34495E"))
        p.drawText(QRectF(leg_x + 100, 4, 88, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Ремонты")

        if not self._items:
            p.setPen(QColor("#7F8C8D"))
            p.drawText(QRectF(0, pad_t, w, chart_h), Qt.AlignmentFlag.AlignCenter, "Нет данных за выбранный период")
            p.end()
            return

        max_val = max((int(it.get("total") or 0) for it in self._items), default=0)
        if max_val <= 0:
            p.setPen(QColor("#7F8C8D"))
            p.drawText(QRectF(0, pad_t, w, chart_h), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            p.end()
            return

        f_axis = QFont("Segoe UI", 8)
        p.setFont(f_axis)
        grid_steps = 4
        for step in range(grid_steps + 1):
            frac = step / grid_steps
            y = pad_t + chart_h - frac * chart_h
            p.setPen(QPen(QColor("#E8EFEA") if step > 0 else QColor("#BDCBC2"), 1.0))
            p.drawLine(int(pad_l), int(y), int(w - pad_r), int(y))
            val_lbl = str(int(round(max_val * frac)))
            p.setPen(QColor("#7F8C8D"))
            p.drawText(QRectF(2, y - 8, pad_l - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_lbl)

        n = len(self._items)
        slot_w = chart_w / max(1, n)
        bar_w = max(5.0, min(32.0, slot_w * 0.62))
        rep_w = max(3.0, bar_w * 0.36)

        f_val = QFont("Segoe UI", 7 if n > 20 else 8)
        f_val.setBold(True)
        f_lbl = QFont("Segoe UI", 7 if n > 20 else 8)

        for idx, it in enumerate(self._items):
            tot = int(it.get("total") or 0)
            rep = int(it.get("repairs") or 0)
            cx = pad_l + idx * slot_w + slot_w / 2.0
            bx = cx - bar_w / 2.0

            if tot > 0:
                bh = max(3.0, (tot / max_val) * (chart_h - 14.0))
                by = pad_t + chart_h - bh
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#2E9E5B"))
                p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 3.0, 3.0)

                if rep > 0:
                    rh = max(2.0, (rep / max_val) * (chart_h - 14.0))
                    ry = pad_t + chart_h - rh
                    p.setBrush(QColor("#3498DB"))
                    p.drawRoundedRect(QRectF(bx + bar_w - rep_w, ry, rep_w, rh), 2.0, 2.0)

                p.setFont(f_val)
                p.setPen(QColor("#145A32"))
                p.drawText(
                    QRectF(cx - slot_w * 0.55, by - 15, slot_w * 1.1, 14),
                    Qt.AlignmentFlag.AlignCenter,
                    str(tot),
                )

            p.setFont(f_lbl)
            p.setPen(QColor("#566573"))
            p.drawText(
                QRectF(cx - slot_w * 0.55, pad_t + chart_h + 4, slot_w * 1.1, 18),
                Qt.AlignmentFlag.AlignCenter,
                str(it.get("label") or ""),
            )

        p.end()


class _HorizontalMasterChart(QWidget):
    """Crisp vector horizontal bar chart comparing masters for the selected period."""

    BAR_COLORS = ["#198744", "#2E86C1", "#D68910", "#7D3C98", "#16A085", "#C0392B", "#5D6D7E"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._masters: List[Dict[str, Any]] = []
        self.setMinimumHeight(140)

    def set_data(self, masters: List[Dict[str, Any]]) -> None:
        self._masters = list(masters or [])
        needed_h = max(120, 34 + len(self._masters) * 34)
        self.setMinimumHeight(needed_h)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p.fillRect(QRectF(0, 0, w, h), QColor("#FFFFFF"))

        f_hdr = QFont("Segoe UI", 9)
        f_hdr.setBold(True)
        p.setFont(f_hdr)
        p.setPen(QColor("#145A32"))
        p.drawText(QRectF(8, 4, w - 16, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Сравнение по мастерам")

        if not self._masters:
            p.setPen(QColor("#7F8C8D"))
            p.drawText(QRectF(0, 26, w, h - 26), Qt.AlignmentFlag.AlignCenter, "Нет данных")
            p.end()
            return

        max_tot = max((int(m.get("total") or 0) for m in self._masters), default=1) or 1
        label_w = 108.0
        right_w = 72.0
        track_w = max(50.0, w - label_w - right_w - 16.0)
        y = 32.0

        f_name = QFont("Segoe UI", 9)
        f_name.setBold(True)
        f_val = QFont("Segoe UI", 8.5)
        f_val.setBold(True)

        for idx, m in enumerate(self._masters):
            name = str(m.get("master") or "—")
            tot = int(m.get("total") or 0)
            pct = float(m.get("share_pct") or 0.0)
            col = QColor(self.BAR_COLORS[idx % len(self.BAR_COLORS)])

            p.setFont(f_name)
            p.setPen(QColor("#1C2833"))
            p.drawText(QRectF(8, y, label_w - 6, 24), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#EEF4F0"))
            p.drawRoundedRect(QRectF(label_w, y + 4, track_w, 16), 5, 5)

            bw = max(6.0, (tot / max_tot) * track_w) if tot > 0 else 0.0
            if bw > 0:
                p.setBrush(col)
                p.drawRoundedRect(QRectF(label_w, y + 4, bw, 16), 5, 5)

            p.setFont(f_val)
            p.setPen(QColor("#2C3E50"))
            p.drawText(
                QRectF(label_w + track_w + 8, y, right_w, 24),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"{tot} ({pct:.0f}%)",
            )
            y += 32.0

        p.end()


class _WeekdayRhythmChart(QWidget):
    """Compact QPainter bar chart showing workload distribution across weekdays (Пн–Вс) + calendar records."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._counts: List[int] = [0] * 7
        self._title: str = "Ритм мастерской по дням недели"
        self._summary: str = ""
        self.setMinimumHeight(190)

    def set_data(self, counts: List[int], title: str = "", summary: str = "") -> None:
        arr = [int(x or 0) for x in (counts or [])]
        while len(arr) < 7:
            arr.append(0)
        self._counts = arr[:7]
        if title:
            self._title = title
        self._summary = summary or ""
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p.fillRect(QRectF(0, 0, w, h), QColor("#FFFFFF"))

        f_hdr = QFont("Segoe UI", 9.5)
        f_hdr.setBold(True)
        p.setFont(f_hdr)
        p.setPen(QColor("#145A32"))
        p.drawText(QRectF(6, 2, w - 12, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

        top_y = 24.0
        if self._summary:
            f_sub = QFont("Segoe UI", 8.2)
            p.setFont(f_sub)
            p.setPen(QColor("#566573"))
            p.drawText(QRectF(6, top_y, w - 12, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._summary)
            top_y += 20.0

        pad_l, pad_r, pad_t, pad_b = 10.0, 10.0, top_y + 12.0, 24.0
        chart_w = max(60.0, w - pad_l - pad_r)
        chart_h = max(40.0, h - pad_t - pad_b)

        max_v = max(self._counts) if self._counts else 0
        if max_v <= 0:
            p.setPen(QColor("#7F8C8D"))
            p.drawText(QRectF(0, pad_t, w, chart_h), Qt.AlignmentFlag.AlignCenter, "Нет данных за год")
            p.end()
            return

        # Baseline
        p.setPen(QPen(QColor("#D5E2DA"), 1.0))
        p.drawLine(int(pad_l), int(pad_t + chart_h), int(w - pad_r), int(pad_t + chart_h))

        slot_w = chart_w / 7.0
        bar_w = max(14.0, min(36.0, slot_w * 0.56))
        f_val = QFont("Segoe UI", 8)
        f_val.setBold(True)
        f_lbl = QFont("Segoe UI", 8.5)

        for idx in range(7):
            val = self._counts[idx]
            cx = pad_l + idx * slot_w + slot_w / 2.0
            bx = cx - bar_w / 2.0
            is_peak = val == max_v and val > 0
            is_wknd = idx >= 5

            if val > 0:
                bh = max(4.0, (val / max_v) * (chart_h - 14.0))
                by = pad_t + chart_h - bh
                p.setPen(Qt.PenStyle.NoPen)
                if is_peak:
                    col = QColor("#198744")
                elif is_wknd:
                    col = QColor("#A9C3B4")
                else:
                    col = QColor("#67B887")
                p.setBrush(col)
                p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 4.0, 4.0)

                p.setFont(f_val)
                p.setPen(QColor("#145A32") if is_peak else QColor("#2C3E50"))
                p.drawText(
                    QRectF(cx - slot_w * 0.5, by - 16, slot_w, 15),
                    Qt.AlignmentFlag.AlignCenter,
                    f"{val:,}".replace(",", " "),
                )

            p.setFont(f_lbl)
            p.setPen(QColor("#145A32") if is_peak else (QColor("#9A5B52") if is_wknd else QColor("#566573")))
            p.drawText(
                QRectF(cx - slot_w * 0.5, pad_t + chart_h + 3, slot_w, 18),
                Qt.AlignmentFlag.AlignCenter,
                WEEKDAY_SHORT_RU[idx],
            )

        p.end()


class _ReportPrintPreviewDialog(QDialog):
    """Print / PDF preview dialog for Monthly & Yearly Reports."""

    def __init__(self, html: str, default_pdf_name: str, parent=None):
        super().__init__(parent)
        self._html = html
        self._default_pdf = default_pdf_name
        self.setWindowTitle("Печать отчёта / PDF")
        self.resize(860, 680)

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
        b_print.setObjectName("PrimaryBtn")
        b_print.clicked.connect(self._print_now)
        b_close = QPushButton("Закрыть")
        b_close.clicked.connect(self.reject)
        btns.addWidget(b_pdf)
        btns.addWidget(b_print)
        btns.addStretch(1)
        btns.addWidget(b_close)
        root.addLayout(btns)

    def _apply_margins(self, printer: QPrinter) -> None:
        try:
            printer.setPageMargins(QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)
        except Exception:
            pass

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self._apply_margins(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)
            self.accept()

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить отчёт в PDF", self._default_pdf, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self._apply_margins(printer)
        doc = QTextDocument()
        doc.setHtml(self._html)
        doc.print_(printer)
        QMessageBox.information(self, "PDF сохранён", f"Отчёт сохранён:\n{path}")


class ReportsTab(QWidget):
    """
    Password-protected Monthly & Yearly Reports tab («Отчёты»):
    - Section 1: Картриджи
    - Section 2: Техника
    - Section 3: По клиенту (monthly/custom statement across Cartridges + Printers + Typography)
    """

    billed_changed = Signal()

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._unlocked: bool = True
        self._loaded_once: bool = False
        self._section: str = "cartridges"  # "cartridges" | "printers" | "client"
        self._mode: str = "month"          # "month" | "year"
        self._last_report: Dict[str, Any] = {}
        self._last_yearly_highlights: Dict[str, Any] = {}

        self._build_ui()
        self._apply_styles()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_report_page(), 1)

    def _build_report_page(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(10)

        # ---- Top Toolbar Card (2 compact rows so MainWindow fits 1024-1280px monitors cleanly!) ----
        top_card = QFrame()
        top_card.setObjectName("ReportCard")
        tb_root = QVBoxLayout(top_card)
        tb_root.setContentsMargins(10, 7, 10, 7)
        tb_root.setSpacing(6)
        tb_row1 = QHBoxLayout()
        tb_row1.setSpacing(8)
        tb_row2 = QHBoxLayout()
        tb_row2.setSpacing(8)

        # Section pills: Картриджи | Техника (BOTH active!)
        sec_frame = QFrame()
        sec_frame.setObjectName("ReportSegFrame")
        sf_lay = QHBoxLayout(sec_frame)
        sf_lay.setContentsMargins(3, 3, 3, 3)
        sf_lay.setSpacing(3)
        self.section_group = QButtonGroup(self)
        self.section_group.setExclusive(True)

        self.btn_sec_cart = QPushButton("Картриджи")
        self.btn_sec_cart.setCheckable(True)
        self.btn_sec_cart.setChecked(True)
        self.btn_sec_cart.setProperty("repSeg", True)
        self.btn_sec_cart.setFixedHeight(26)
        self.btn_sec_cart.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sec_cart.clicked.connect(lambda: self._set_section("cartridges"))

        self.btn_sec_equip = QPushButton("Принтеры")
        self.btn_sec_equip.setCheckable(True)
        self.btn_sec_equip.setProperty("repSeg", True)
        self.btn_sec_equip.setFixedHeight(26)
        self.btn_sec_equip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sec_equip.clicked.connect(lambda: self._set_section("printers"))

        self.btn_sec_comp = QPushButton("Компьютеры")
        self.btn_sec_comp.setCheckable(True)
        self.btn_sec_comp.setProperty("repSeg", True)
        self.btn_sec_comp.setFixedHeight(26)
        self.btn_sec_comp.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sec_comp.clicked.connect(lambda: self._set_section("computers"))

        self.btn_sec_client = QPushButton("По клиенту")
        self.btn_sec_client.setCheckable(True)
        self.btn_sec_client.setProperty("repSeg", True)
        self.btn_sec_client.setFixedHeight(26)
        self.btn_sec_client.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sec_client.clicked.connect(lambda: self._set_section("client"))

        self.section_group.addButton(self.btn_sec_cart)
        self.section_group.addButton(self.btn_sec_equip)
        self.section_group.addButton(self.btn_sec_comp)
        self.section_group.addButton(self.btn_sec_client)
        sf_lay.addWidget(self.btn_sec_cart)
        sf_lay.addWidget(self.btn_sec_equip)
        sf_lay.addWidget(self.btn_sec_comp)
        sf_lay.addWidget(self.btn_sec_client)

        # Period mode pills (Месячный / Годовой)
        self.mode_frame = QFrame()
        mode_frame = self.mode_frame
        mode_frame.setObjectName("ReportSegFrame")
        mf_lay = QHBoxLayout(mode_frame)
        mf_lay.setContentsMargins(3, 3, 3, 3)
        mf_lay.setSpacing(3)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.btn_mode_month = QPushButton("Месячный")
        self.btn_mode_month.setCheckable(True)
        self.btn_mode_month.setChecked(True)
        self.btn_mode_month.setProperty("repSeg", True)
        self.btn_mode_month.setFixedHeight(26)
        self.btn_mode_month.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_month.clicked.connect(lambda: self._set_mode("month"))

        self.btn_mode_year = QPushButton("Годовой")
        self.btn_mode_year.setCheckable(True)
        self.btn_mode_year.setProperty("repSeg", True)
        self.btn_mode_year.setFixedHeight(26)
        self.btn_mode_year.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_year.clicked.connect(lambda: self._set_mode("year"))

        self.mode_group.addButton(self.btn_mode_month)
        self.mode_group.addButton(self.btn_mode_year)
        mf_lay.addWidget(self.btn_mode_month)
        mf_lay.addWidget(self.btn_mode_year)

        self.month_combo = UnifiedSelectBox(min_width=116, fixed_width=122, accent_hex="#198744")
        for idx, m_name in enumerate(MONTH_NAMES_RU, start=1):
            self.month_combo.addItem(m_name, idx)
        self.month_combo.setCurrentIndex(max(0, datetime.now().month - 1))
        self.month_combo.currentIndexChanged.connect(lambda _: self.recalculate())

        self.year_combo = UnifiedSelectBox(min_width=86, fixed_width=90, accent_hex="#198744")
        self.year_combo.currentIndexChanged.connect(lambda _: self.recalculate())

        self.file_combo = UnifiedSelectBox(min_width=126, fixed_width=136, accent_hex="#198744")
        self.file_combo.currentIndexChanged.connect(lambda _: self.recalculate())

        self.btn_print_rep = QPushButton("Печать / PDF")
        btn_print = self.btn_print_rep
        btn_print.setFixedHeight(28)
        btn_print.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_print.clicked.connect(self._open_print_preview)

        tb_row1.addWidget(sec_frame)
        tb_row1.addStretch(1)
        tb_row1.addWidget(btn_print)
        tb_row2.addWidget(mode_frame)
        tb_row2.addWidget(self.month_combo)
        tb_row2.addWidget(self.year_combo)
        tb_row2.addWidget(self.file_combo)
        tb_row2.addStretch(1)
        tb_root.addLayout(tb_row1)
        tb_root.addLayout(tb_row2)
        root.addWidget(top_card)

        # ---- Scrollable Analytics Body ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")

        body = QWidget()
        body.setObjectName("ReportsScrollBody")
        body.setStyleSheet("QWidget#ReportsScrollBody { background: transparent; }")
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 0, 2, 10)
        b_lay.setSpacing(10)

        self.subtitle_lbl = QLabel("")
        self.subtitle_lbl.setStyleSheet("color: #5D7366; font-size: 9pt; font-weight: 600; padding-left: 2px;")
        b_lay.addWidget(self.subtitle_lbl)

        # 4 KPI Summary Cards (dynamic titles for Cartridges vs Equipment)
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self.kpi1_title, self.kpi1_val, self.kpi1_sub = self._make_kpi_card(kpi_row, "ВСЕГО СДЕЛАНО", "#145A32")
        self.kpi2_title, self.kpi2_val, self.kpi2_sub = self._make_kpi_card(kpi_row, "ЗАПРАВКИ", "#198744")
        self.kpi3_title, self.kpi3_val, self.kpi3_sub = self._make_kpi_card(kpi_row, "РЕМОНТЫ", "#1B4F72")
        self.kpi4_title, self.kpi4_val, self.kpi4_sub = self._make_kpi_card(kpi_row, "СРЕДНЕЕ В ДЕНЬ", "#2C3E50")
        b_lay.addLayout(kpi_row)

        # Timeline Chart Card
        chart_card = QFrame()
        chart_card.setObjectName("ReportCard")
        cc_lay = QVBoxLayout(chart_card)
        cc_lay.setContentsMargins(10, 8, 10, 8)
        self.timeline_chart = _VerticalBarChart()
        cc_lay.addWidget(self.timeline_chart)
        b_lay.addWidget(chart_card)

        # Masters Breakdown: Table + Horizontal Comparison Chart
        masters_row = QHBoxLayout()
        masters_row.setSpacing(10)

        m_tbl_card = QFrame()
        m_tbl_card.setObjectName("ReportCard")
        mt_lay = QVBoxLayout(m_tbl_card)
        mt_lay.setContentsMargins(12, 10, 12, 10)
        mt_lay.setSpacing(6)
        m_hdr = QLabel("Итоги по мастерам")
        m_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        mt_lay.addWidget(m_hdr)

        self.masters_tbl = QTableWidget(0, 6)
        self.masters_tbl.setHorizontalHeaderLabels(["Мастер", "Всего", "Заправки", "Ремонты", "Ср./день", "Доля"])
        self.masters_tbl.verticalHeader().setVisible(False)
        self.masters_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.masters_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.masters_tbl.setAlternatingRowColors(True)
        self.masters_tbl.setMinimumHeight(150)
        mh = self.masters_tbl.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 74), (2, 82), (3, 82), (4, 78), (5, 72)):
            mh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.masters_tbl.setColumnWidth(c, w)
        mt_lay.addWidget(self.masters_tbl)

        m_chart_card = QFrame()
        m_chart_card.setObjectName("ReportCard")
        mc_lay = QVBoxLayout(m_chart_card)
        mc_lay.setContentsMargins(12, 10, 12, 10)
        self.masters_chart = _HorizontalMasterChart()
        mc_lay.addWidget(self.masters_chart)

        masters_row.addWidget(m_tbl_card, 3)
        masters_row.addWidget(m_chart_card, 2)
        b_lay.addLayout(masters_row)

        self.ext_payout_card = QFrame()
        self.ext_payout_card.setObjectName("ReportCard")
        ep_lay = QVBoxLayout(self.ext_payout_card)
        ep_lay.setContentsMargins(12, 10, 12, 10)
        ep_lay.setSpacing(6)
        ep_hdr = QLabel("Сверка выплат сторонним мастерам (2-й мастер — вычет из нашей выручки)")
        ep_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #922B21; background: transparent;")
        ep_lay.addWidget(ep_hdr)

        self.ext_payout_tbl = QTableWidget(0, 5)
        self.ext_payout_tbl.setHorizontalHeaderLabels(
            ["Сторонний мастер", "Заказов", "Сумма клиенту", "К выплате 2-му", "Наша выручка"]
        )
        self.ext_payout_tbl.verticalHeader().setVisible(False)
        self.ext_payout_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.ext_payout_tbl.setAlternatingRowColors(True)
        self.ext_payout_tbl.setMinimumHeight(105)
        self.ext_payout_tbl.setMaximumHeight(200)
        eph = self.ext_payout_tbl.horizontalHeader()
        eph.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 80), (2, 120), (3, 130), (4, 120)):
            eph.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.ext_payout_tbl.setColumnWidth(c, w)
        ep_lay.addWidget(self.ext_payout_tbl)
        self.ext_payout_card.setVisible(False)
        b_lay.addWidget(self.ext_payout_card)

        # Yearly Month-by-Month Breakdown Table (visible ONLY in Year mode)
        self.months_card = QFrame()
        self.months_card.setObjectName("ReportCard")
        mo_lay = QVBoxLayout(self.months_card)
        mo_lay.setContentsMargins(12, 10, 12, 10)
        mo_lay.setSpacing(6)
        mo_hdr = QLabel("Разбивка по месяцам года")
        mo_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        mo_lay.addWidget(mo_hdr)

        self.months_tbl = QTableWidget(0, 4)
        self.months_tbl.setHorizontalHeaderLabels(["Месяц", "Всего сделано", "Заправки", "Ремонты"])
        self.months_tbl.verticalHeader().setVisible(False)
        self.months_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.months_tbl.setAlternatingRowColors(True)
        self.months_tbl.setMinimumHeight(260)
        moh = self.months_tbl.horizontalHeader()
        moh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 118), (2, 118), (3, 118)):
            moh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.months_tbl.setColumnWidth(c, w)
        mo_lay.addWidget(self.months_tbl)
        self.months_card.setVisible(False)
        b_lay.addWidget(self.months_card)

        # ==================== YEARLY HIGHLIGHTS DASHBOARD (Year mode: Cartridges & Printers) ====================
        self.yearly_highlights_host = QWidget()
        self.yearly_highlights_host.setObjectName("YearlyHighlightsHost")
        self.yearly_highlights_host.setStyleSheet("QWidget#YearlyHighlightsHost { background: transparent; }")
        yh_lay = QVBoxLayout(self.yearly_highlights_host)
        yh_lay.setContentsMargins(0, 2, 0, 0)
        yh_lay.setSpacing(10)

        # Banner card with title + Year-over-Year pills
        yh_hdr_card = QFrame()
        yh_hdr_card.setObjectName("YearlyBannerCard")
        yh_hdr_lay = QHBoxLayout(yh_hdr_card)
        yh_hdr_lay.setContentsMargins(14, 9, 14, 9)
        yh_hdr_lay.setSpacing(10)
        self.yh_banner_title = QLabel("Итоги года — расширенная аналитика")
        self.yh_banner_title.setStyleSheet("font-size: 10.5pt; font-weight: 800; color: #145A32; background: transparent;")
        self.yh_yoy_lbl = QLabel("")
        self.yh_yoy_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.yh_yoy_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.yh_yoy_lbl.setStyleSheet("font-size: 8.8pt; color: #566573; background: transparent;")
        yh_hdr_lay.addWidget(self.yh_banner_title)
        yh_hdr_lay.addStretch(1)
        yh_hdr_lay.addWidget(self.yh_yoy_lbl)
        yh_lay.addWidget(yh_hdr_card)

        # 4 Highlight KPI Cards ("Вау-блок" масштаба года)
        yh_kpi_row = QHBoxLayout()
        yh_kpi_row.setSpacing(10)
        self.yh_k1_t, self.yh_k1_v, self.yh_k1_s = self._make_kpi_card(yh_kpi_row, "МАТЕРИАЛЫ ГОДА", "#145A32", highlight=True)
        self.yh_k2_t, self.yh_k2_v, self.yh_k2_s = self._make_kpi_card(yh_kpi_row, "ОБЪЁМ ПЕЧАТИ", "#198744", highlight=True)
        self.yh_k3_t, self.yh_k3_v, self.yh_k3_s = self._make_kpi_card(yh_kpi_row, "ЭКО-ЭФФЕКТ", "#1B4F72", highlight=True)
        self.yh_k4_t, self.yh_k4_v, self.yh_k4_s = self._make_kpi_card(yh_kpi_row, "ЮРЛИЦА / ФИЗ. ЛИЦА", "#2C3E50", highlight=True)
        yh_lay.addLayout(yh_kpi_row)

        # Row 1 of Yearly Detail Cards (Left: Parts or Brands+Classes | Right: Toners or Failure Structure)
        yh_row1 = QHBoxLayout()
        yh_row1.setSpacing(10)

        yh_c1 = QFrame()
        yh_c1.setObjectName("ReportCard")
        yh_c1_lay = QVBoxLayout(yh_c1)
        yh_c1_lay.setContentsMargins(12, 10, 12, 10)
        yh_c1_lay.setSpacing(6)
        self.yh_tbl1_hdr = QLabel("Детализация ремонтов и замен")
        self.yh_tbl1_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        yh_c1_lay.addWidget(self.yh_tbl1_hdr)
        self.yh_classes_lbl = QLabel("")
        self.yh_classes_lbl.setWordWrap(True)
        self.yh_classes_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.yh_classes_lbl.setStyleSheet(
            "QLabel { background: #F4FAF6; border: 1px solid #D5E8DC; border-radius: 6px; "
            "padding: 5px 8px; font-size: 8.6pt; color: #1C2833; }"
        )
        self.yh_classes_lbl.setVisible(False)
        yh_c1_lay.addWidget(self.yh_classes_lbl)
        self.yh_tbl1 = self._make_compact_table(["Операция / деталь", "Шт."], col_widths=[(1, 96)], min_h=190)
        yh_c1_lay.addWidget(self.yh_tbl1)

        yh_c2 = QFrame()
        yh_c2.setObjectName("ReportCard")
        yh_c2_lay = QVBoxLayout(yh_c2)
        yh_c2_lay.setContentsMargins(12, 10, 12, 10)
        yh_c2_lay.setSpacing(6)
        self.yh_tbl2_hdr = QLabel("Рейтинг тонеров и чернил")
        self.yh_tbl2_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        yh_c2_lay.addWidget(self.yh_tbl2_hdr)
        self.yh_tbl2 = self._make_compact_table(["Материал", "Заправок"], col_widths=[(1, 96)], min_h=190)
        yh_c2_lay.addWidget(self.yh_tbl2)

        yh_row1.addWidget(yh_c1, 1)
        yh_row1.addWidget(yh_c2, 1)
        yh_lay.addLayout(yh_row1)

        # Row 2 of Yearly Detail Cards (Left: Veterans by № or Mileage Veterans | Right: Frequent Guests [Printers] or Weekday Chart [Cartridges])
        yh_row2 = QHBoxLayout()
        yh_row2.setSpacing(10)

        yh_c3 = QFrame()
        yh_c3.setObjectName("ReportCard")
        yh_c3_lay = QVBoxLayout(yh_c3)
        yh_c3_lay.setContentsMargins(12, 10, 12, 10)
        yh_c3_lay.setSpacing(6)
        self.yh_tbl3_hdr = QLabel("«Долгожители года» (Топ картриджей по №)")
        self.yh_tbl3_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        yh_c3_lay.addWidget(self.yh_tbl3_hdr)
        self.yh_tbl3 = self._make_compact_table(
            ["№", "Модель", "Клиент", "Визитов"],
            col_widths=[(0, 74), (1, 124), (3, 76)],
            stretch_col=2,
            min_h=175,
        )
        yh_c3_lay.addWidget(self.yh_tbl3)

        self.yh_guests_card = QFrame()
        self.yh_guests_card.setObjectName("ReportCard")
        yh_g_lay = QVBoxLayout(self.yh_guests_card)
        yh_g_lay.setContentsMargins(12, 10, 12, 10)
        yh_g_lay.setSpacing(6)
        self.yh_guests_hdr = QLabel("«Частые гости» (повторные визиты по S/n)")
        self.yh_guests_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        yh_g_lay.addWidget(self.yh_guests_hdr)
        self.yh_guests_tbl = self._make_compact_table(
            ["S/n", "Аппарат", "Клиент", "Визитов"],
            col_widths=[(0, 96), (1, 130), (3, 72)],
            stretch_col=2,
            min_h=175,
        )
        yh_g_lay.addWidget(self.yh_guests_tbl)

        self.yh_weekday_card_inline = QFrame()
        self.yh_weekday_card_inline.setObjectName("ReportCard")
        yh_wi_lay = QVBoxLayout(self.yh_weekday_card_inline)
        yh_wi_lay.setContentsMargins(12, 10, 12, 10)
        self.yh_weekday_chart_cart = _WeekdayRhythmChart()
        yh_wi_lay.addWidget(self.yh_weekday_chart_cart)

        yh_row2.addWidget(yh_c3, 1)
        yh_row2.addWidget(self.yh_guests_card, 1)
        yh_row2.addWidget(self.yh_weekday_card_inline, 1)
        yh_lay.addLayout(yh_row2)

        # Row 3 (Printers only): Top Clients for Equipment + Weekday Rhythm & Calendar Records
        self.yh_prn_row3_host = QWidget()
        self.yh_prn_row3_host.setStyleSheet("background: transparent;")
        yh_r3 = QHBoxLayout(self.yh_prn_row3_host)
        yh_r3.setContentsMargins(0, 0, 0, 0)
        yh_r3.setSpacing(10)

        yh_pc = QFrame()
        yh_pc.setObjectName("ReportCard")
        yh_pc_lay = QVBoxLayout(yh_pc)
        yh_pc_lay.setContentsMargins(12, 10, 12, 10)
        yh_pc_lay.setSpacing(6)
        yh_pc_hdr = QLabel("Топ клиентов по технике за год")
        yh_pc_hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        yh_pc_lay.addWidget(yh_pc_hdr)
        self.yh_prn_clients_tbl = self._make_compact_table(["Клиент", "Шт. (%)"], col_widths=[(1, 96)], min_h=190)
        yh_pc_lay.addWidget(self.yh_prn_clients_tbl)

        yh_pw = QFrame()
        yh_pw.setObjectName("ReportCard")
        yh_pw_lay = QVBoxLayout(yh_pw)
        yh_pw_lay.setContentsMargins(12, 10, 12, 10)
        self.yh_weekday_chart_prn = _WeekdayRhythmChart()
        yh_pw_lay.addWidget(self.yh_weekday_chart_prn)

        yh_r3.addWidget(yh_pc, 1)
        yh_r3.addWidget(yh_pw, 1)
        yh_lay.addWidget(self.yh_prn_row3_host)

        self.yearly_highlights_host.setVisible(False)
        b_lay.addWidget(self.yearly_highlights_host)

        # Top 2 tables side-by-side (dynamic titles)
        tops_row = QHBoxLayout()
        tops_row.setSpacing(10)

        self.top1_hdr, self.top1_tbl = self._make_top_table_card(tops_row, "Топ клиентов за период", "Клиент")
        self.top2_hdr, self.top2_tbl = self._make_top_table_card(tops_row, "Топ моделей картриджей", "Модель")
        b_lay.addLayout(tops_row)

        b_lay.addStretch(1)
        scroll.setWidget(body)

        self.client_report_widget = ClientReportWidget(self.config, self.cache_db, parent=self)
        self.client_report_widget.billed_changed.connect(self.billed_changed.emit)

        self.body_stack = QStackedWidget()
        self.body_stack.addWidget(scroll)
        self.body_stack.addWidget(self.client_report_widget)
        root.addWidget(self.body_stack, 1)
        return page

    @staticmethod
    def _make_kpi_card(parent_row: QHBoxLayout, title: str, accent_hex: str, highlight: bool = False):
        card = QFrame()
        card.setObjectName("YearlyKpiCard" if highlight else "ReportCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-size: 8.2pt; font-weight: 700; color: #5D7366; background: transparent;")
        v_lbl = QLabel("0")
        v_lbl.setStyleSheet(f"font-size: 19pt; font-weight: 800; color: {accent_hex}; background: transparent;")
        s_lbl = QLabel("")
        s_lbl.setStyleSheet("font-size: 8.4pt; color: #566573; background: transparent;")

        lay.addWidget(t_lbl)
        lay.addWidget(v_lbl)
        lay.addWidget(s_lbl)
        parent_row.addWidget(card, 1)
        return t_lbl, v_lbl, s_lbl

    @staticmethod
    def _make_top_table_card(parent_row: QHBoxLayout, title: str, col0_title: str):
        card = QFrame()
        card.setObjectName("ReportCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        hdr = QLabel(title)
        hdr.setStyleSheet("font-size: 10pt; font-weight: 700; color: #145A32; background: transparent;")
        lay.addWidget(hdr)

        tbl = QTableWidget(0, 2)
        tbl.setHorizontalHeaderLabels([col0_title, "Шт."])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setAlternatingRowColors(True)
        tbl.setMinimumHeight(210)
        th = tbl.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        tbl.setColumnWidth(1, 88)
        lay.addWidget(tbl)

        parent_row.addWidget(card, 1)
        return hdr, tbl

    @staticmethod
    def _make_compact_table(
        headers: List[str],
        col_widths: Optional[List[Any]] = None,
        stretch_col: int = 0,
        min_h: int = 180,
    ) -> QTableWidget:
        tbl = QTableWidget(0, len(headers))
        tbl.setHorizontalHeaderLabels(headers)
        tbl.verticalHeader().setVisible(False)
        tbl.verticalHeader().setDefaultSectionSize(26)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.setAlternatingRowColors(True)
        tbl.setMinimumHeight(min_h)
        th = tbl.horizontalHeader()
        for c in range(len(headers)):
            th.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch if c == stretch_col else QHeaderView.ResizeMode.Fixed)
        for c, w in (col_widths or []):
            if 0 <= int(c) < len(headers):
                th.setSectionResizeMode(int(c), QHeaderView.ResizeMode.Fixed)
                tbl.setColumnWidth(int(c), int(w))
        return tbl

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            ReportsTab {
                background-color: #F0F4F2;
            }
            QFrame#ReportLockCard, QFrame#ReportCard {
                background-color: #FFFFFF;
                border: 1px solid #C8D8CE;
                border-radius: 10px;
            }
            QFrame#YearlyBannerCard {
                background-color: #E9F7EF;
                border: 1.5px solid #A9DFBF;
                border-radius: 10px;
            }
            QFrame#YearlyKpiCard {
                background-color: #F7FCF9;
                border: 1px solid #B7DFC7;
                border-radius: 10px;
            }
            QFrame#ReportSegFrame {
                background-color: #EDF6F0;
                border: 1px solid #C5DDD0;
                border-radius: 10px;
            }
            QFrame#ReportSegFrame QPushButton[repSeg="true"] {
                background-color: transparent;
                border: none;
                border-radius: 8px;
                padding: 0px 12px;
                font-size: 9pt;
                font-weight: 600;
                color: #2C3E50;
            }
            QFrame#ReportSegFrame QPushButton[repSeg="true"]:hover:!checked {
                background-color: #DCEEE2;
            }
            QFrame#ReportSegFrame QPushButton[repSeg="true"]:checked {
                background-color: #198744;
                color: #FFFFFF;
            }
            QFrame#ReportSegFrame QPushButton[repSeg="true"]:disabled {
                color: #95A5A6;
            }
            """
        )

    def focus_password_if_locked(self) -> None:
        pass

    # ==================== DATA REFRESH & RENDER ====================
    def refresh_if_unlocked(self) -> None:
        self._loaded_once = True
        self.refresh_controls_and_recalculate()

    def _set_section(self, section: str) -> None:
        if section in ("printers", "computers", "client"):
            sec = section
        else:
            sec = "cartridges"
        if sec == self._section:
            return
        self._section = sec
        self._sync_toolbar_visibility()
        self.refresh_controls_and_recalculate()

    def _sync_toolbar_visibility(self) -> None:
        is_client = self._section == "client"
        self.mode_frame.setVisible(not is_client)
        self.month_combo.setVisible((not is_client) and self._mode == "month")
        self.year_combo.setVisible(not is_client)
        self.file_combo.setVisible(self._section == "cartridges")
        self.btn_print_rep.setVisible(not is_client)
        self.ext_payout_card.setVisible(self._section == "computers")
        self.months_card.setVisible((not is_client) and self._mode == "year")
        self.yearly_highlights_host.setVisible(self._mode == "year" and self._section in ("cartridges", "printers"))
        self.body_stack.setCurrentIndex(1 if is_client else 0)

    def _set_mode(self, mode: str) -> None:
        self._mode = "year" if mode == "year" else "month"
        self.month_combo.setVisible(self._mode == "month")
        self.months_card.setVisible(self._mode == "year")
        self.yearly_highlights_host.setVisible(self._mode == "year" and self._section in ("cartridges", "printers"))
        self.recalculate()

    def refresh_controls_and_recalculate(self) -> None:
        self._sync_toolbar_visibility()
        if self._section == "client":
            self.client_report_widget.refresh_clients()
            self.client_report_widget.recalculate()
            return

        if self._section == "printers":
            all_recs = filter_out_migrated_computer_records(
                self.cache_db.get_printer_records_for_reports(),
                self.cache_db.get_computer_records_for_reports(),
            )
        elif self._section == "computers":
            all_recs = self.cache_db.get_computer_records_for_reports()
        else:
            all_recs = self.cache_db.get_records_for_reports()

        years = available_report_years(all_recs)

        cur_year = self.year_combo.currentData()
        self.year_combo.blockSignals(True)
        self.year_combo.clear()
        for y in years:
            self.year_combo.addItem(str(y), y)
        idx_y = self.year_combo.findData(cur_year)
        if idx_y >= 0:
            self.year_combo.setCurrentIndex(idx_y)
        else:
            now_y = datetime.now().year
            idx_now = self.year_combo.findData(now_y)
            self.year_combo.setCurrentIndex(idx_now if idx_now >= 0 else 0)
        self.year_combo.blockSignals(False)

        if self._section == "cartridges":
            cur_file = self.file_combo.currentData()
            self.file_combo.blockSignals(True)
            self.file_combo.clear()
            self.file_combo.addItem("Все файлы", "")
            for tbl in self.config.get_tables():
                self.file_combo.addItem(tbl["name"], tbl["spreadsheet_id"])
            idx_f = self.file_combo.findData(cur_file)
            self.file_combo.setCurrentIndex(idx_f if idx_f >= 0 else 0)
            self.file_combo.blockSignals(False)

        self.recalculate(preloaded_records=all_recs)

    def recalculate(self, preloaded_records: Optional[List[Dict[str, Any]]] = None) -> None:
        if not self._unlocked:
            return
        year = int(self.year_combo.currentData() or datetime.now().year)
        month = int(self.month_combo.currentData() or datetime.now().month)

        self._last_yearly_highlights = {}
        if self._section == "printers":
            if preloaded_records is not None:
                records = preloaded_records
            else:
                records = filter_out_migrated_computer_records(
                    self.cache_db.get_printer_records_for_reports(),
                    self.cache_db.get_computer_records_for_reports(),
                )
            rep = compute_printer_report(records, mode=self._mode, year=year, month=month)
            self._last_report = rep
            self._render_printer_report(rep)
            if self._mode == "year":
                hl = compute_printer_yearly_highlights(records, year=year)
                self._last_yearly_highlights = hl
                self._render_printer_yearly_highlights(hl)
            else:
                self.yearly_highlights_host.setVisible(False)
        elif self._section == "computers":
            records = (
                preloaded_records
                if preloaded_records is not None
                else self.cache_db.get_computer_records_for_reports()
            )
            rep = compute_computer_report(records, mode=self._mode, year=year, month=month)
            self._last_report = rep
            self.yearly_highlights_host.setVisible(False)
            self._render_computer_report(rep)
        else:
            file_id = str(self.file_combo.currentData() or "")
            records = (
                preloaded_records
                if preloaded_records is not None
                else self.cache_db.get_records_for_reports(file_id=file_id)
            )
            rep = compute_cartridge_report(
                records,
                mode=self._mode,
                year=year,
                month=month,
                file_id=file_id,
            )
            self._last_report = rep
            self._render_cartridge_report(rep)
            if self._mode == "year":
                price_items = self.cache_db.get_price_items(category="all_cartridges")
                toners_cfg = list(self.config.get("toners") or [])
                hl = compute_cartridge_yearly_highlights(
                    records,
                    year=year,
                    file_id=file_id,
                    price_items=price_items,
                    known_toners=toners_cfg,
                )
                self._last_yearly_highlights = hl
                self._render_cartridge_yearly_highlights(hl)
            else:
                self.yearly_highlights_host.setVisible(False)

    def _render_cartridge_report(self, rep: Dict[str, Any]) -> None:
        scope_lbl = self.file_combo.currentText() or "Все файлы"
        self.subtitle_lbl.setText(
            f"{rep['period_title']}  •  Журнал: {scope_lbl}  •  Списанные картриджи не учитываются"
        )

        tot = int(rep["total_done"])
        ref = int(rep["refills_total"])
        rem = int(rep["repairs_total"])
        ref_pct = round((ref / tot) * 100.0, 1) if tot > 0 else 0.0
        rem_pct = round((rem / tot) * 100.0, 1) if tot > 0 else 0.0

        self.kpi1_title.setText("ВСЕГО СДЕЛАНО")
        self.kpi1_val.setText(f"{tot:,}".replace(",", " "))
        self.kpi1_sub.setText(f"Лазерные: {rep['laser_count']}  •  Струйные: {rep['inkjet_count']}")

        self.kpi2_title.setText("ЗАПРАВКИ")
        self.kpi2_val.setText(f"{ref:,}".replace(",", " "))
        self.kpi2_sub.setText(f"{ref_pct:.1f}% от всех работ")

        self.kpi3_title.setText("РЕМОНТЫ")
        self.kpi3_val.setText(f"{rem:,}".replace(",", " "))
        self.kpi3_sub.setText(f"{rem_pct:.1f}% от всех картриджей")

        self.kpi4_title.setText("СРЕДНЕЕ В ДЕНЬ")
        self.kpi4_val.setText(str(rep["avg_per_day"]))
        self.kpi4_sub.setText(f"Раб. дней: {rep['active_days']}  •  Клиентов: {rep['unique_clients']}")

        chart_title = (
            f"Динамика по месяцам ({rep['year']} г.)"
            if rep["mode"] == "year"
            else f"Динамика по дням ({MONTH_NAMES_RU[rep['month'] - 1]} {rep['year']})"
        )
        self.timeline_chart.set_data(
            rep["timeline"],
            title=chart_title,
            empty_text="За выбранный период картриджей не было",
        )

        self.masters_tbl.setHorizontalHeaderLabels(["Мастер", "Всего", "Заправки", "Ремонты", "Ср./день", "Доля"])
        masters = rep["by_master"]
        self.masters_tbl.setRowCount(len(masters))
        for r, m in enumerate(masters):
            self.masters_tbl.setItem(r, 0, QTableWidgetItem(m["master"]))
            self._set_center_cell(self.masters_tbl, r, 1, str(m["total"]), bold=True)
            self._set_center_cell(self.masters_tbl, r, 2, str(m["refills"]))
            self._set_center_cell(self.masters_tbl, r, 3, str(m["repairs"]))
            self._set_center_cell(self.masters_tbl, r, 4, f"{float(m.get('avg_per_day') or 0):.1f}")
            self._set_center_cell(self.masters_tbl, r, 5, f"{m['share_pct']:.1f}%")

        self.masters_chart.set_data(masters)

        if rep["mode"] == "year":
            self.months_tbl.setHorizontalHeaderLabels(["Месяц", "Всего сделано", "Заправки", "Ремонты"])
            tl = rep["timeline"]
            self.months_tbl.setRowCount(len(tl) + 1)
            for r, b in enumerate(tl):
                self.months_tbl.setItem(r, 0, QTableWidgetItem(b["full_label"]))
                self._set_center_cell(self.months_tbl, r, 1, str(b["total"]))
                self._set_center_cell(self.months_tbl, r, 2, str(b["refills"]))
                self._set_center_cell(self.months_tbl, r, 3, str(b["repairs"]))
            r_tot = len(tl)
            self._set_left_bold(self.months_tbl, r_tot, 0, "ИТОГО ЗА ГОД")
            self._set_center_cell(self.months_tbl, r_tot, 1, str(tot), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 2, str(ref), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 3, str(rem), bold=True)

        self.top1_hdr.setText("Топ клиентов за период")
        self.top1_tbl.setHorizontalHeaderLabels(["Клиент", "Шт."])
        self._fill_top_table(self.top1_tbl, rep["top_clients"])

        self.top2_hdr.setText("Топ моделей картриджей")
        self.top2_tbl.setHorizontalHeaderLabels(["Модель", "Шт."])
        self._fill_top_table(self.top2_tbl, rep["top_models"])

    def _render_printer_report(self, rep: Dict[str, Any]) -> None:
        self.subtitle_lbl.setText(
            f"{rep['period_title']}  •  Уникальных аппаратов (S/n): {rep['unique_serials']}  •  Клиентов: {rep['unique_clients']}"
        )

        tot = int(rep["total_done"])
        to_c = int(rep["to_total"])
        rem = int(rep["repairs_total"])
        to_pct = round((to_c / tot) * 100.0, 1) if tot > 0 else 0.0
        rem_pct = round((rem / tot) * 100.0, 1) if tot > 0 else 0.0

        self.kpi1_title.setText("ВСЕГО ВЫПОЛНЕНО")
        self.kpi1_val.setText(f"{tot:,}".replace(",", " "))
        self.kpi1_sub.setText(f"Принтеры/МФУ: {rep['printers_count']}  •  ПК/прочее: {rep['pc_other_count']}")

        self.kpi2_title.setText("ТО И ПРОФИЛАКТИКА")
        self.kpi2_val.setText(f"{to_c:,}".replace(",", " "))
        self.kpi2_sub.setText(f"{to_pct:.1f}% обращений с ТО")

        self.kpi3_title.setText("РЕМОНТЫ / ЗАМЕНЫ")
        self.kpi3_val.setText(f"{rem:,}".replace(",", " "))
        self.kpi3_sub.setText(f"{rem_pct:.1f}% с ремонтом узлов")

        self.kpi4_title.setText("СРЕДНЕЕ В ДЕНЬ")
        self.kpi4_val.setText(str(rep["avg_per_day"]))
        self.kpi4_sub.setText(f"Раб. дней: {rep['active_days']}  •  Уник. S/n: {rep['unique_serials']}")

        chart_title = (
            f"Техника — динамика по месяцам ({rep['year']} г.)"
            if rep["mode"] == "year"
            else f"Техника — динамика по дням ({MONTH_NAMES_RU[rep['month'] - 1]} {rep['year']})"
        )
        self.timeline_chart.set_data(
            rep["timeline"],
            title=chart_title,
            empty_text="За выбранный период ремонтов техники не было",
        )

        self.masters_tbl.setHorizontalHeaderLabels(["Мастер", "Всего", "ТО", "Ремонты", "Ср./день", "Доля"])
        masters = rep["by_master"]
        self.masters_tbl.setRowCount(len(masters))
        for r, m in enumerate(masters):
            self.masters_tbl.setItem(r, 0, QTableWidgetItem(m["master"]))
            self._set_center_cell(self.masters_tbl, r, 1, str(m["total"]), bold=True)
            self._set_center_cell(self.masters_tbl, r, 2, str(m["to_count"]))
            self._set_center_cell(self.masters_tbl, r, 3, str(m["repairs"]))
            self._set_center_cell(self.masters_tbl, r, 4, f"{float(m.get('avg_per_day') or 0):.1f}")
            self._set_center_cell(self.masters_tbl, r, 5, f"{m['share_pct']:.1f}%")

        self.masters_chart.set_data(masters)

        if rep["mode"] == "year":
            self.months_tbl.setHorizontalHeaderLabels(["Месяц", "Всего работ", "ТО и профилактика", "Ремонты / замены"])
            tl = rep["timeline"]
            self.months_tbl.setRowCount(len(tl) + 1)
            for r, b in enumerate(tl):
                self.months_tbl.setItem(r, 0, QTableWidgetItem(b["full_label"]))
                self._set_center_cell(self.months_tbl, r, 1, str(b["total"]))
                self._set_center_cell(self.months_tbl, r, 2, str(b["to_count"]))
                self._set_center_cell(self.months_tbl, r, 3, str(b["repairs"]))
            r_tot = len(tl)
            self._set_left_bold(self.months_tbl, r_tot, 0, "ИТОГО ЗА ГОД")
            self._set_center_cell(self.months_tbl, r_tot, 1, str(tot), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 2, str(to_c), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 3, str(rem), bold=True)

        self.top1_hdr.setText("Топ моделей техники")
        self.top1_tbl.setHorizontalHeaderLabels(["Аппарат", "Шт."])
        self._fill_top_table(self.top1_tbl, rep["top_devices"])

        self.top2_hdr.setText("Топ выполненных работ")
        self.top2_tbl.setHorizontalHeaderLabels(["Вид работы", "Шт."])
        self._fill_top_table(self.top2_tbl, rep["top_works"])

    def _render_computer_report(self, rep: Dict[str, Any]) -> None:
        fmt_r = lambda n: f"{int(n or 0):,} ₽".replace(",", " ")
        self.subtitle_lbl.setText(
            f"{rep['period_title']}  •  Клиентов: {rep['unique_clients']}  •  Уник. S/n: {rep['unique_serials']}  •  В прибыль идёт (Итого − Отдать 2-му)"
        )
        tot = int(rep["total_done"])
        gross = int(rep["total_gross_rub"])
        payout = int(rep["total_ext_payout_rub"])
        our = int(rep["total_our_rev_rub"])

        self.kpi1_title.setText("РЕМОНТОВ ПК / ЭЛЕКТРОНИКИ")
        self.kpi1_val.setText(f"{tot:,}".replace(",", " "))
        self.kpi1_sub.setText(f"Ср./день: {rep['avg_per_day']}  •  С 2-м мастером: {rep['ext_jobs_count']}")

        self.kpi2_title.setText("ВЫРУЧКА (ИТОГО)")
        self.kpi2_val.setText(fmt_r(gross))
        self.kpi2_sub.setText("Общая сумма по клиентам")

        self.kpi3_title.setText("ОТДАТЬ 2-МУ МАСТЕРУ")
        self.kpi3_val.setText(fmt_r(payout))
        self.kpi3_sub.setText(f"Сторонних мастеров: {len(rep['ext_payouts'])}")

        self.kpi4_title.setText("НАША ВЫРУЧКА (ЧИСТАЯ)")
        self.kpi4_val.setText(fmt_r(our))
        self.kpi4_sub.setText("Итого минус выплаты 2-му мастеру")

        chart_title = (
            f"Компьютеры — динамика по месяцам ({rep['year']} г.)"
            if rep["mode"] == "year"
            else f"Компьютеры — динамика по дням ({MONTH_NAMES_RU[rep['month'] - 1]} {rep['year']})"
        )
        self.timeline_chart.set_data(
            rep["timeline"],
            title=chart_title,
            empty_text="За выбранный период ремонтов ПК не было",
        )

        self.masters_tbl.setHorizontalHeaderLabels(["Мастер", "Всего", "Итого", "2-му", "Наша", "Доля"])
        masters = rep["by_master"]
        self.masters_tbl.setRowCount(len(masters))
        for r, m in enumerate(masters):
            self.masters_tbl.setItem(r, 0, QTableWidgetItem(m["master"]))
            self._set_center_cell(self.masters_tbl, r, 1, str(m["total"]), bold=True)
            self._set_center_cell(self.masters_tbl, r, 2, fmt_r(m["gross_rub"]))
            self._set_center_cell(self.masters_tbl, r, 3, fmt_r(m["payout_rub"]))
            self._set_center_cell(self.masters_tbl, r, 4, fmt_r(m["our_rub"]), bold=True)
            self._set_center_cell(self.masters_tbl, r, 5, f"{m['share_pct']:.1f}%")
        self.masters_chart.set_data(masters)

        self.ext_payout_card.setVisible(True)
        exts = rep["ext_payouts"]
        if exts:
            self.ext_payout_tbl.setRowCount(len(exts) + 1)
            for r, e in enumerate(exts):
                self._set_left_bold(self.ext_payout_tbl, r, 0, e["master"])
                self._set_center_cell(self.ext_payout_tbl, r, 1, str(e["jobs"]))
                self._set_center_cell(self.ext_payout_tbl, r, 2, fmt_r(e["gross_rub"]))
                self._set_center_cell(self.ext_payout_tbl, r, 3, fmt_r(e["payout_rub"]), bold=True)
                self._set_center_cell(self.ext_payout_tbl, r, 4, fmt_r(e["our_rub"]))
            r_t = len(exts)
            self._set_left_bold(self.ext_payout_tbl, r_t, 0, "ИТОГО К ВЫПЛАТЕ")
            self._set_center_cell(self.ext_payout_tbl, r_t, 1, str(rep["ext_jobs_count"]), bold=True)
            self._set_center_cell(self.ext_payout_tbl, r_t, 2, fmt_r(sum(x["gross_rub"] for x in exts)), bold=True)
            self._set_center_cell(self.ext_payout_tbl, r_t, 3, fmt_r(payout), bold=True)
            self._set_center_cell(self.ext_payout_tbl, r_t, 4, fmt_r(sum(x["our_rub"] for x in exts)), bold=True)
        else:
            self.ext_payout_tbl.setRowCount(1)
            self.ext_payout_tbl.setItem(0, 0, QTableWidgetItem("За выбранный период выплат сторонним мастерам нет"))
            for c in range(1, 5):
                self._set_center_cell(self.ext_payout_tbl, 0, c, "—")

        if rep["mode"] == "year":
            self.months_tbl.setHorizontalHeaderLabels(["Месяц", "Ремонтов", "Выплаты 2-му", "Наша выручка"])
            tl = rep["timeline"]
            self.months_tbl.setRowCount(len(tl) + 1)
            for r, b in enumerate(tl):
                self.months_tbl.setItem(r, 0, QTableWidgetItem(b["full_label"]))
                self._set_center_cell(self.months_tbl, r, 1, str(b["total"]))
                self._set_center_cell(self.months_tbl, r, 2, fmt_r(b["payout_rub"]))
                self._set_center_cell(self.months_tbl, r, 3, fmt_r(b["our_rub"]), bold=True)
            r_tot = len(tl)
            self._set_left_bold(self.months_tbl, r_tot, 0, "ИТОГО ЗА ГОД")
            self._set_center_cell(self.months_tbl, r_tot, 1, str(tot), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 2, fmt_r(payout), bold=True)
            self._set_center_cell(self.months_tbl, r_tot, 3, fmt_r(our), bold=True)

        self.top1_hdr.setText("Топ типов электроники")
        self.top1_tbl.setHorizontalHeaderLabels(["Тип", "Шт."])
        self._fill_top_table(self.top1_tbl, rep["top_types"])

        self.top2_hdr.setText("Топ выполненных работ ПК")
        self.top2_tbl.setHorizontalHeaderLabels(["Вид работы", "Шт."])
        self._fill_top_table(self.top2_tbl, rep["top_works"])

    @staticmethod
    def _set_center_cell(tbl: QTableWidget, row: int, col: int, text: str, bold: bool = False) -> None:
        it = QTableWidgetItem(text)
        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        if bold:
            fb = it.font()
            fb.setBold(True)
            it.setFont(fb)
        tbl.setItem(row, col, it)

    @staticmethod
    def _set_left_bold(tbl: QTableWidget, row: int, col: int, text: str) -> None:
        it = QTableWidgetItem(text)
        fb = it.font()
        fb.setBold(True)
        it.setFont(fb)
        tbl.setItem(row, col, it)

    @staticmethod
    def _fill_top_table(tbl: QTableWidget, items: List[Dict[str, Any]]) -> None:
        tbl.setRowCount(len(items))
        for r, it in enumerate(items):
            tbl.setItem(r, 0, QTableWidgetItem(f"{r + 1}. {it['name']}"))
            c_it = QTableWidgetItem(str(it["count"]))
            c_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            fb = c_it.font()
            fb.setBold(True)
            c_it.setFont(fb)
            tbl.setItem(r, 1, c_it)

    @staticmethod
    def _format_yoy_rich_text(yoy: Dict[str, Any]) -> str:
        if not yoy or not yoy.get("has_prev"):
            prev_y = yoy.get("prev_year") if isinstance(yoy, dict) else ""
            return f"<span style='color:#7F8C8D;'>Нет данных за {prev_y} г. для сравнения</span>" if prev_y else ""
        parts: List[str] = [f"<span style='color:#566573;'>К {yoy['prev_year']} г.:</span>"]
        for lbl, key in (("Всего", "total_pct"), ("Ремонты", "repairs_pct"), ("Ср./день", "avg_pct"), ("Клиенты", "clients_pct")):
            val = yoy.get(key)
            if val is None:
                continue
            sign = "+" if val > 0 else ""
            col = "#145A32" if val > 0 else ("#922B21" if val < 0 else "#566573")
            parts.append(f"<span style='color:{col};font-weight:700;'>{lbl}: {sign}{val:.1f}%</span>")
        return " &nbsp;•&nbsp; ".join(parts)

    @staticmethod
    def _format_calendar_summary(hl: Dict[str, Any]) -> str:
        parts: List[str] = []
        pd = hl.get("peak_day")
        pm = hl.get("peak_month")
        qm = hl.get("quiet_month")
        if pd:
            parts.append(f"Пик дня: {pd['date_str']} ({pd['count']})")
        if pm:
            parts.append(f"Топ месяц: {pm['name']} ({pm['count']})")
        if qm:
            parts.append(f"Тихий: {qm['name']} ({qm['count']})")
        return "  •  ".join(parts)

    @staticmethod
    def _fmt_big_pages(pages: int) -> str:
        v = int(pages or 0)
        if v >= 1_000_000:
            return f"~{v / 1_000_000.0:.2f} млн".replace(".", ",")
        if v >= 10_000:
            return f"~{v / 1_000.0:.1f} тыс.".replace(".", ",")
        return f"{v:,}".replace(",", " ")

    def _render_cartridge_yearly_highlights(self, hl: Dict[str, Any]) -> None:
        self.yearly_highlights_host.setVisible(True)
        yr = int(hl.get("year") or datetime.now().year)
        self.yh_banner_title.setText(f"Итоги {yr} года — масштаб и детализация работ")
        self.yh_yoy_lbl.setText(self._format_yoy_rich_text(hl.get("yoy") or {}))

        # 4 Showcase KPI cards
        t_kg = str(hl.get("toner_kg", 0.0)).replace(".", ",")
        ink_ml = int(hl.get("ink_total_ml") or 0)
        self.yh_k1_t.setText("РАСХОД МАТЕРИАЛОВ")
        self.yh_k1_v.setText(f"~{t_kg} кг")
        if ink_ml > 0:
            self.yh_k1_s.setText(f"тонера  •  чернил: {ink_ml:,} мл".replace(",", " "))
        else:
            self.yh_k1_s.setText(f"тонера на {hl.get('laser_refills', 0):,} заправок".replace(",", " "))

        self.yh_k2_t.setText("ОБЪЁМ ПЕЧАТИ КЛИЕНТОВ")
        self.yh_k2_v.setText(self._fmt_big_pages(int(hl.get("est_total_pages") or 0)))
        self.yh_k2_s.setText("стр. по ресурсу заправленных")

        self.yh_k3_t.setText("ЭКО-ЭФФЕКТ ГОДА")
        self.yh_k3_v.setText(f"{int(hl.get('eco_saved_count') or 0):,}".replace(",", " "))
        self.yh_k3_s.setText(f"вторая жизнь (~{int(hl.get('eco_plastic_kg') or 0):,} кг пластика)".replace(",", " "))

        self.yh_k4_t.setText("ЮРЛИЦА / ФИЗ. ЛИЦА")
        self.yh_k4_v.setText(f"{hl.get('b2b_pct', 0):.0f}% / {hl.get('b2c_pct', 0):.0f}%")
        new_c = hl.get("new_orgs_count")
        new_part = f"  •  Новых: +{new_c}" if new_c is not None else ""
        self.yh_k4_s.setText(f"Орг.: {hl.get('unique_orgs', 0)}{new_part}")

        # Row 1: Parts & Statuses | Toners & Ink
        self.yh_classes_lbl.setVisible(False)
        self.yh_tbl1_hdr.setText("Детализация ремонтов и замен")
        self.yh_tbl1.setHorizontalHeaderLabels(["Операция / деталь", "Шт."])
        parts_rows = hl.get("parts_rows") or []
        self.yh_tbl1.setRowCount(max(1, len(parts_rows)))
        if parts_rows:
            for r, it in enumerate(parts_rows):
                self.yh_tbl1.setItem(r, 0, QTableWidgetItem(str(it["name"])))
                self._set_center_cell(self.yh_tbl1, r, 1, f"{int(it['count']):,}".replace(",", " "), bold=True)
        else:
            self.yh_tbl1.setItem(0, 0, QTableWidgetItem("Замен деталей не отмечено"))
            self._set_center_cell(self.yh_tbl1, 0, 1, "—")

        self.yh_tbl2_hdr.setText("Рейтинг тонеров и чернил")
        self.yh_tbl2.setHorizontalHeaderLabels(["Материал", "Заправок"])
        toner_rows = hl.get("toner_rows") or []
        self.yh_tbl2.setRowCount(max(1, len(toner_rows)))
        if toner_rows:
            for r, it in enumerate(toner_rows):
                self.yh_tbl2.setItem(r, 0, QTableWidgetItem(str(it["name"])))
                self._set_center_cell(self.yh_tbl2, r, 1, f"{int(it['count']):,}".replace(",", " "), bold=True)
        else:
            self.yh_tbl2.setItem(0, 0, QTableWidgetItem("Тонеры в записях не указывались"))
            self._set_center_cell(self.yh_tbl2, 0, 1, "—")

        # Row 2: Veterans by № | Weekday Rhythm Chart (inline)
        self.yh_guests_card.setVisible(False)
        self.yh_prn_row3_host.setVisible(False)
        self.yh_weekday_card_inline.setVisible(True)

        uniq_n = int(hl.get("unique_numbers") or 0)
        self.yh_tbl3_hdr.setText(f"«Долгожители года» (уникальных №: {uniq_n:,})".replace(",", " "))
        self.yh_tbl3.setHorizontalHeaderLabels(["№", "Модель", "Клиент", "Визитов"])
        vets = hl.get("veterans") or []
        self.yh_tbl3.setRowCount(max(1, len(vets)))
        if vets:
            for r, v in enumerate(vets):
                self._set_left_bold(self.yh_tbl3, r, 0, f"№ {v['number']}")
                self.yh_tbl3.setItem(r, 1, QTableWidgetItem(str(v["cartridge"])))
                self.yh_tbl3.setItem(r, 2, QTableWidgetItem(str(v["org"])))
                self._set_center_cell(self.yh_tbl3, r, 3, str(v["visits"]), bold=True)
        else:
            self.yh_tbl3.setItem(0, 0, QTableWidgetItem("—"))
            self.yh_tbl3.setItem(0, 1, QTableWidgetItem("Нет повторных визитов"))
            self.yh_tbl3.setItem(0, 2, QTableWidgetItem(""))
            self._set_center_cell(self.yh_tbl3, 0, 3, "—")

        self.yh_weekday_chart_cart.set_data(
            hl.get("weekday_counts") or [0] * 7,
            title="Ритм по дням недели и рекорды года",
            summary=self._format_calendar_summary(hl),
        )

    def _render_printer_yearly_highlights(self, hl: Dict[str, Any]) -> None:
        self.yearly_highlights_host.setVisible(True)
        yr = int(hl.get("year") or datetime.now().year)
        self.yh_banner_title.setText(f"Итоги {yr} года — парк техники и структура работ")
        self.yh_yoy_lbl.setText(self._format_yoy_rich_text(hl.get("yoy") or {}))

        # 4 Showcase KPI cards (NO money, NO component brands!)
        tot_p = int(hl.get("total_fleet_pages") or 0)
        avg_p = int(hl.get("avg_device_pages") or 0)
        self.yh_k1_t.setText("СУММАРНЫЙ ПРОБЕГ ПАРКА")
        self.yh_k1_v.setText(self._fmt_big_pages(tot_p) if tot_p > 0 else "—")
        if avg_p > 0:
            self.yh_k1_s.setText(f"стр.  •  ср. {avg_p:,} стр./аппарат".replace(",", " "))
        else:
            self.yh_k1_s.setText("счётчики за год не указаны")

        ftf = hl.get("first_time_fix_pct")
        self.yh_k2_t.setText("ОЖИВИЛИ С ПЕРВОГО РАЗА")
        self.yh_k2_v.setText(f"{ftf:.1f}%" if ftf is not None else "—")
        if ftf is not None:
            self.yh_k2_s.setText(f"без возврата 30 дн. (S/n: {hl.get('unique_serials', 0)})")
        else:
            self.yh_k2_s.setText(f"уникальных S/n: {hl.get('unique_serials', 0)}")

        self.yh_k3_t.setText("ЮРЛИЦА / ФИЗ. ЛИЦА")
        self.yh_k3_v.setText(f"{hl.get('b2b_pct', 0):.0f}% / {hl.get('b2c_pct', 0):.0f}%")
        new_c = hl.get("new_clients_count")
        new_part = f"  •  Новых: +{new_c}" if new_c is not None else ""
        self.yh_k3_s.setText(f"Орг.: {hl.get('unique_orgs', 0)}{new_part}")

        self.yh_k4_t.setText("КОМАНДНЫЕ РЕМОНТЫ")
        self.yh_k4_v.setText(f"{int(hl.get('team_repairs_count') or 0):,}".replace(",", " "))
        self.yh_k4_s.setText("сложных аппаратов сделано вдвоём")

        # Row 1: Brands + Device classes | Failure / work categories
        classes = hl.get("device_classes") or []
        if classes:
            cls_txt = " &nbsp;•&nbsp; ".join(
                f"<b>{c['name']}</b>: {c['count']} ({c['pct']:.0f}%)" for c in classes
            )
            self.yh_classes_lbl.setText(f"<span style='color:#145A32;font-weight:700;'>Классы:</span> {cls_txt}")
            self.yh_classes_lbl.setVisible(True)
        else:
            self.yh_classes_lbl.setVisible(False)

        self.yh_tbl1_hdr.setText("Топ брендов техники")
        self.yh_tbl1.setHorizontalHeaderLabels(["Бренд", "Шт. (%)"])
        brands = hl.get("top_brands") or []
        self.yh_tbl1.setRowCount(max(1, len(brands)))
        if brands:
            for r, it in enumerate(brands):
                self.yh_tbl1.setItem(r, 0, QTableWidgetItem(f"{r + 1}. {it['name']}"))
                self._set_center_cell(self.yh_tbl1, r, 1, f"{it['count']} ({it['pct']:.0f}%)", bold=True)
        else:
            self.yh_tbl1.setItem(0, 0, QTableWidgetItem("Нет данных"))
            self._set_center_cell(self.yh_tbl1, 0, 1, "—")

        self.yh_tbl2_hdr.setText("Структура поломок (по видам работ)")
        self.yh_tbl2.setHorizontalHeaderLabels(["Категория", "Шт. (%)"])
        cats = hl.get("work_categories") or []
        self.yh_tbl2.setRowCount(max(1, len(cats)))
        if cats:
            for r, it in enumerate(cats):
                self.yh_tbl2.setItem(r, 0, QTableWidgetItem(str(it["name"])))
                self._set_center_cell(self.yh_tbl2, r, 1, f"{it['count']} ({it['pct']:.0f}%)", bold=True)
        else:
            self.yh_tbl2.setItem(0, 0, QTableWidgetItem("Нет данных"))
            self._set_center_cell(self.yh_tbl2, 0, 1, "—")

        # Row 2: Mileage Veterans | Frequent Guests (S/n)
        self.yh_weekday_card_inline.setVisible(False)
        self.yh_guests_card.setVisible(True)
        self.yh_prn_row3_host.setVisible(True)

        self.yh_tbl3_hdr.setText("«Ветераны пробега» (Топ по счётчику)")
        self.yh_tbl3.setHorizontalHeaderLabels(["Аппарат", "Клиент", "S/n", "Пробег"])
        m_vets = hl.get("mileage_veterans") or []
        self.yh_tbl3.setRowCount(max(1, len(m_vets)))
        if m_vets:
            for r, v in enumerate(m_vets):
                self.yh_tbl3.setItem(r, 0, QTableWidgetItem(str(v["device"])))
                self.yh_tbl3.setItem(r, 1, QTableWidgetItem(str(v["client"])))
                self.yh_tbl3.setItem(r, 2, QTableWidgetItem(str(v["serial"])))
                self._set_center_cell(self.yh_tbl3, r, 3, f"{int(v['pages']):,}".replace(",", " "), bold=True)
        else:
            self.yh_tbl3.setItem(0, 0, QTableWidgetItem("Счётчики не заполнены"))
            for c in (1, 2, 3):
                self._set_center_cell(self.yh_tbl3, 0, c, "—")

        guests = hl.get("frequent_guests") or []
        self.yh_guests_tbl.setRowCount(max(1, len(guests)))
        if guests:
            for r, g in enumerate(guests):
                self._set_left_bold(self.yh_guests_tbl, r, 0, str(g["serial"]))
                self.yh_guests_tbl.setItem(r, 1, QTableWidgetItem(str(g["device"])))
                self.yh_guests_tbl.setItem(r, 2, QTableWidgetItem(str(g["client"])))
                self._set_center_cell(self.yh_guests_tbl, r, 3, str(g["visits"]), bold=True)
        else:
            self.yh_guests_tbl.setItem(0, 0, QTableWidgetItem("—"))
            self.yh_guests_tbl.setItem(0, 1, QTableWidgetItem("Повторных визитов по S/n нет"))
            self.yh_guests_tbl.setItem(0, 2, QTableWidgetItem(""))
            self._set_center_cell(self.yh_guests_tbl, 0, 3, "—")

        # Row 3: Top Clients for Equipment | Weekday Rhythm Chart
        p_cls = hl.get("top_clients") or []
        self.yh_prn_clients_tbl.setRowCount(max(1, len(p_cls)))
        if p_cls:
            for r, it in enumerate(p_cls):
                self.yh_prn_clients_tbl.setItem(r, 0, QTableWidgetItem(f"{r + 1}. {it['name']}"))
                self._set_center_cell(self.yh_prn_clients_tbl, r, 1, f"{it['count']} ({it['pct']:.0f}%)", bold=True)
        else:
            self.yh_prn_clients_tbl.setItem(0, 0, QTableWidgetItem("Нет данных"))
            self._set_center_cell(self.yh_prn_clients_tbl, 0, 1, "—")

        self.yh_weekday_chart_prn.set_data(
            hl.get("weekday_counts") or [0] * 7,
            title="Ритм мастерской (Пн–Вс) и рекорды года",
            summary=self._format_calendar_summary(hl),
        )

    def _open_print_preview(self) -> None:
        if not self._last_report:
            self.recalculate()
        org_name = str(self.config.get("price_print_org", "ЭКСЕЛЕНТ-ПСКОВ") or "ЭКСЕЛЕНТ-ПСКОВ")
        y = self._last_report.get("year", datetime.now().year)
        m = int(self._last_report.get("month", datetime.now().month))
        period_tag = f"{y}" if self._mode == "year" else f"{y}-{m:02d}"

        if self._section == "printers":
            html = build_printer_report_print_html(self._last_report, org_name=org_name)
            pdf_name = f"Отчёт_Принтеры_X-Сервис_{period_tag}.pdf"
        elif self._section == "computers":
            html = build_computer_report_print_html(self._last_report, org_name=org_name)
            pdf_name = f"Отчёт_Компьютеры_X-Сервис_{period_tag}.pdf"
        else:
            scope_lbl = self.file_combo.currentText() or "Все файлы"
            html = build_report_print_html(self._last_report, org_name=org_name, scope_label=scope_lbl)
            pdf_name = f"Отчёт_Картриджи_X-Сервис_{period_tag}.pdf"

        if self._mode == "year" and self._section in ("cartridges", "printers") and self._last_yearly_highlights:
            extra_html = build_yearly_highlights_print_html(self._last_yearly_highlights)
            html = inject_html_before_body_end(html, extra_html)

        dlg = _ReportPrintPreviewDialog(html, pdf_name, parent=self)
        dlg.exec()
