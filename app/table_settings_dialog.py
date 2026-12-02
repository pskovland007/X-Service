from copy import deepcopy
from typing import Any, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.table_prefs import (
    AVAILABLE_FONTS,
    CLIENT_SEP_STYLES,
    GRID_STYLES,
    default_table_prefs,
)
from app.ui_scale import fit_dialog_to_screen
from app.widgets import UnifiedSelectBox


class TableSettingsDialog(QDialog):
    """
    Table display settings dialog adapted for both desktop and 768p laptop screens:
    - Body lives in a borderless QScrollArea so it never overflows behind the Windows taskbar
    - Action buttons (Reset / Cancel / Done) stay permanently pinned at the bottom
    - Every change applies LIVE immediately to the table underneath
    """

    prefs_changed = Signal(dict)

    def __init__(
        self,
        headers: List[str],
        current_prefs: Dict[str, Any],
        is_search: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.headers = list(headers)
        self.is_search = is_search
        self._initial_snapshot = deepcopy(current_prefs)
        self._loading = True

        self.setWindowTitle("Настройки отображения таблицы")
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        body = QWidget()
        body.setObjectName("TblSetBody")
        body.setStyleSheet("QWidget#TblSetBody { background: transparent; }")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 4, 0)
        body_lay.setSpacing(8)

        # ---- Section 1: Font, Scale, Density, Grid ----
        box_view = QGroupBox("Шрифт, масштаб и вид таблицы")
        g1 = QGridLayout(box_view)
        g1.setContentsMargins(10, 8, 10, 8)
        g1.setHorizontalSpacing(10)
        g1.setVerticalSpacing(6)
        g1.setColumnMinimumWidth(0, 124)
        g1.setColumnStretch(1, 1)

        # Row 0: Scale
        g1.addWidget(QLabel("Масштаб таблицы:"), 0, 0)
        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(0, 0, 0, 0)
        scale_row.setSpacing(8)
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setMinimumHeight(28)
        self.scale_slider.setRange(85, 140)
        self.scale_slider.setSingleStep(5)
        self.scale_slider.setPageStep(10)
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(85, 140)
        self.scale_spin.setSingleStep(5)
        self.scale_spin.setSuffix(" %")
        self.scale_spin.setFixedSize(86, 26)
        self.scale_slider.valueChanged.connect(self.scale_spin.setValue)
        self.scale_spin.valueChanged.connect(self.scale_slider.setValue)
        self.scale_spin.valueChanged.connect(self._emit_live)
        scale_row.addWidget(self.scale_slider, 1)
        scale_row.addWidget(self.scale_spin)
        g1.addLayout(scale_row, 0, 1)

        # Row 1: Font + Mono №
        g1.addWidget(QLabel("Шрифт:"), 1, 0)
        font_row = QHBoxLayout()
        font_row.setContentsMargins(0, 0, 0, 0)
        font_row.setSpacing(10)
        self.font_combo = UnifiedSelectBox(min_width=150)
        self.font_combo.addItems(AVAILABLE_FONTS)
        self.font_combo.currentIndexChanged.connect(self._emit_live)
        self.chk_mono_num = QCheckBox("Consolas для «№»")
        self.chk_mono_num.toggled.connect(self._emit_live)
        font_row.addWidget(self.font_combo, 1)
        font_row.addWidget(self.chk_mono_num)
        g1.addLayout(font_row, 1, 1)

        # Row 2: Density + Word wrap
        g1.addWidget(QLabel("Высота строк:"), 2, 0)
        dens_row = QHBoxLayout()
        dens_row.setContentsMargins(0, 0, 0, 0)
        dens_row.setSpacing(10)
        self.density_combo = UnifiedSelectBox(min_width=150)
        self.density_combo.addItem("Компактная", "compact")
        self.density_combo.addItem("Обычная", "normal")
        self.density_combo.addItem("Свободная", "comfortable")
        self.density_combo.currentIndexChanged.connect(self._emit_live)
        self.chk_word_wrap = QCheckBox("Перенос длинных строк")
        self.chk_word_wrap.toggled.connect(self._emit_live)
        dens_row.addWidget(self.density_combo, 1)
        dens_row.addWidget(self.chk_word_wrap)
        g1.addLayout(dens_row, 2, 1)

        # Row 3: Grid lines
        g1.addWidget(QLabel("Линии сетки:"), 3, 0)
        self.grid_combo = UnifiedSelectBox(min_width=210)
        for gid, glabel in GRID_STYLES:
            self.grid_combo.addItem(glabel, gid)
        self.grid_combo.currentIndexChanged.connect(self._emit_live)
        g1.addWidget(self.grid_combo, 3, 1)

        # Row 4: Stretch width checkbox
        self.chk_stretch = QCheckBox("Растягивать таблицу на всю ширину окна")
        self.chk_stretch.toggled.connect(self._emit_live)
        g1.addWidget(self.chk_stretch, 4, 1)

        body_lay.addWidget(box_view)

        # ---- Section 2: Day & Client Separation ----
        box_sep = QGroupBox("Разделение дней и клиентов")
        g2 = QGridLayout(box_sep)
        g2.setContentsMargins(10, 8, 10, 8)
        g2.setHorizontalSpacing(10)
        g2.setVerticalSpacing(6)
        g2.setColumnMinimumWidth(0, 124)
        g2.setColumnStretch(1, 1)

        g2.addWidget(QLabel("Разделение клиентов:"), 0, 0)
        self.client_sep_combo = UnifiedSelectBox(min_width=210)
        for sid, slabel in CLIENT_SEP_STYLES:
            self.client_sep_combo.addItem(slabel, sid)
        self.client_sep_combo.currentIndexChanged.connect(self._emit_live)
        g2.addWidget(self.client_sep_combo, 0, 1)

        self.chk_day_gap = QCheckBox("Визуальный отступ между разными днями")
        self.chk_day_gap.toggled.connect(self._emit_live)
        g2.addWidget(self.chk_day_gap, 1, 1)

        body_lay.addWidget(box_sep)

        # ---- Section 3: Columns ----
        box_cols = QGroupBox("Колонки: видимость и выравнивание")
        bc_lay = QVBoxLayout(box_cols)
        bc_lay.setContentsMargins(10, 6, 10, 8)
        bc_lay.setSpacing(4)

        inner = QWidget()
        inner.setObjectName("ColsGridHost")
        c_grid = QGridLayout(inner)
        c_grid.setContentsMargins(2, 2, 2, 2)
        c_grid.setHorizontalSpacing(12)
        c_grid.setVerticalSpacing(4)
        c_grid.setColumnStretch(0, 1)

        h_name = QLabel("Колонка")
        h_name.setStyleSheet("font-weight: 600; color: #566573; font-size: 9pt;")
        h_vis = QLabel("Показ")
        h_vis.setStyleSheet("font-weight: 600; color: #566573; font-size: 9pt;")
        h_aln = QLabel("Выравнивание")
        h_aln.setStyleSheet("font-weight: 600; color: #566573; font-size: 9pt;")
        c_grid.addWidget(h_name, 0, 0)
        c_grid.addWidget(h_vis, 0, 1, Qt.AlignmentFlag.AlignCenter)
        c_grid.addWidget(h_aln, 0, 2, Qt.AlignmentFlag.AlignCenter)

        self._vis_checks: List[QCheckBox] = []
        self._align_groups: List[QButtonGroup] = []
        self._align_buttons: List[Dict[str, QPushButton]] = []

        inner.setStyleSheet(
            """
            QWidget#ColsGridHost { background: transparent; }
            QWidget#ColsGridHost QPushButton[alignSeg="true"] {
                padding: 1px 10px;
                font-size: 8.8pt;
                border: 1px solid #BDC3C7;
                background-color: #FFFFFF;
                color: #34495E;
                border-radius: 5px;
            }
            QWidget#ColsGridHost QPushButton[alignSeg="true"]:hover {
                background-color: #F0F3F4;
            }
            QWidget#ColsGridHost QPushButton[alignSeg="true"]:checked {
                background-color: #EAFAF1;
                border: 1.5px solid #198744;
                color: #145A32;
                font-weight: 600;
            }
            """
        )

        for idx, title in enumerate(self.headers):
            row = idx + 1
            lbl = QLabel(title)
            lbl.setStyleSheet("font-weight: 500;")
            c_grid.addWidget(lbl, row, 0)

            chk = QCheckBox()
            chk.toggled.connect(self._emit_live)
            self._vis_checks.append(chk)
            c_grid.addWidget(chk, row, 1, Qt.AlignmentFlag.AlignCenter)

            seg_row = QHBoxLayout()
            seg_row.setContentsMargins(0, 0, 0, 0)
            seg_row.setSpacing(4)
            grp = QButtonGroup(self)
            grp.setExclusive(True)
            btn_map: Dict[str, QPushButton] = {}
            for code, label in (("left", "Слева"), ("center", "Центр"), ("right", "Справа")):
                b = QPushButton(label)
                b.setCheckable(True)
                b.setProperty("alignSeg", True)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setFixedHeight(24)
                b.setMinimumWidth(64)
                b.clicked.connect(self._emit_live)
                grp.addButton(b)
                btn_map[code] = b
                seg_row.addWidget(b)
            self._align_groups.append(grp)
            self._align_buttons.append(btn_map)
            c_grid.addLayout(seg_row, row, 2)

        bc_lay.addWidget(inner)
        body_lay.addWidget(box_cols)
        body_lay.addStretch(1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # ---- Pinned Bottom Bar (always visible above taskbar!) ----
        sep_line = QFrame()
        sep_line.setFrameShape(QFrame.Shape.HLine)
        sep_line.setStyleSheet("color: #D5DBDB;")
        root.addWidget(sep_line)

        bottom = QHBoxLayout()
        btn_reset = QPushButton("Сбросить по умолчанию")
        btn_reset.setFixedHeight(28)
        btn_reset.clicked.connect(self._reset_defaults)
        btn_cancel = QPushButton("Отмена")
        btn_cancel.setFixedHeight(28)
        btn_cancel.clicked.connect(self._cancel_and_restore)
        btn_done = QPushButton("Готово")
        btn_done.setObjectName("PrimaryBtn")
        btn_done.setFixedHeight(28)
        btn_done.clicked.connect(self.accept)

        bottom.addWidget(btn_reset)
        bottom.addStretch()
        bottom.addWidget(btn_cancel)
        bottom.addWidget(btn_done)
        root.addLayout(bottom)

        self._load_into_ui(current_prefs)
        self._loading = False
        body.adjustSize()
        pref_w = max(570, body.sizeHint().width() + 42)
        pref_h = body.sizeHint().height() + 72
        fit_dialog_to_screen(self, pref_w, pref_h, parent=parent, min_w=520, min_h=400)

    def _load_into_ui(self, prefs: Dict[str, Any]) -> None:
        self._loading = True
        self.scale_spin.setValue(int(prefs.get("scale_pct", 100)))
        f_idx = self.font_combo.findText(str(prefs.get("font_family", "Segoe UI")))
        self.font_combo.setCurrentIndex(f_idx if f_idx >= 0 else 0)
        self.chk_mono_num.setChecked(bool(prefs.get("mono_number", False)))

        d_idx = self.density_combo.findData(str(prefs.get("density", "normal")))
        self.density_combo.setCurrentIndex(d_idx if d_idx >= 0 else 1)
        self.chk_word_wrap.setChecked(bool(prefs.get("word_wrap", False)))
        self.chk_stretch.setChecked(bool(prefs.get("stretch_to_window", False)))

        g_idx = self.grid_combo.findData(str(prefs.get("grid_style", "horizontal")))
        self.grid_combo.setCurrentIndex(g_idx if g_idx >= 0 else 1)

        self.chk_day_gap.setChecked(bool(prefs.get("day_gap", True)))
        c_idx = self.client_sep_combo.findData(str(prefs.get("client_sep", "line")))
        self.client_sep_combo.setCurrentIndex(c_idx if c_idx >= 0 else 0)

        hidden = set(int(c) for c in (prefs.get("hidden_columns") or []))
        aligns = prefs.get("alignments") or {}
        for idx in range(len(self.headers)):
            self._vis_checks[idx].setChecked(idx not in hidden)
            a_val = str(aligns.get(str(idx), "left"))
            btn = self._align_buttons[idx].get(a_val, self._align_buttons[idx]["left"])
            btn.setChecked(True)
        self._loading = False

    def collect_prefs(self) -> Dict[str, Any]:
        hidden = [i for i, cb in enumerate(self._vis_checks) if not cb.isChecked()]
        if len(hidden) >= len(self.headers):
            hidden = []
        aligns = {}
        for i, btn_map in enumerate(self._align_buttons):
            chosen = "left"
            for code, b in btn_map.items():
                if b.isChecked():
                    chosen = code
                    break
            aligns[str(i)] = chosen
        return {
            "scale_pct": int(self.scale_spin.value()),
            "font_family": self.font_combo.currentText(),
            "mono_number": self.chk_mono_num.isChecked(),
            "density": str(self.density_combo.currentData() or "normal"),
            "grid_style": str(self.grid_combo.currentData() or "horizontal"),
            "word_wrap": self.chk_word_wrap.isChecked(),
            "stretch_to_window": self.chk_stretch.isChecked(),
            "day_gap": self.chk_day_gap.isChecked(),
            "client_sep": str(self.client_sep_combo.currentData() or "line"),
            "alignments": aligns,
            "hidden_columns": hidden,
        }

    def _emit_live(self, *_args) -> None:
        if self._loading:
            return
        self.prefs_changed.emit(self.collect_prefs())

    def _reset_defaults(self) -> None:
        self._load_into_ui(default_table_prefs(is_search=self.is_search))
        self.prefs_changed.emit(self.collect_prefs())

    def _cancel_and_restore(self) -> None:
        self.prefs_changed.emit(deepcopy(self._initial_snapshot))
        self.reject()
