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
    def _make_kpi_card(parent_row: QHBoxLayout, title: str, accent_hex: str):
        card = QFrame()
        card.setObjectName("ReportCard")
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
        self.body_stack.setCurrentIndex(1 if is_client else 0)

    def _set_mode(self, mode: str) -> None:
        self._mode = "year" if mode == "year" else "month"
        self.month_combo.setVisible(self._mode == "month")
        self.months_card.setVisible(self._mode == "year")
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
        elif self._section == "computers":
            records = (
                preloaded_records
                if preloaded_records is not None
                else self.cache_db.get_computer_records_for_reports()
            )
            rep = compute_computer_report(records, mode=self._mode, year=year, month=month)
            self._last_report = rep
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

        dlg = _ReportPrintPreviewDialog(html, pdf_name, parent=self)
        dlg.exec()
