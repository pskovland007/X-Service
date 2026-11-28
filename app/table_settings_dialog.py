from copy import deepcopy
from typing import Any, Dict, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from app.table_prefs import (
    AVAILABLE_FONTS,
    CLIENT_SEP_STYLES,
    GRID_STYLES,
    default_table_prefs,
)


class TableSettingsDialog(QDialog):
    """Settings popup opened via the ⚙ gear icon on the right end of any table header."""

    prefs_applied = Signal(dict)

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
        self.prefs = deepcopy(current_prefs)

        self.setWindowTitle("Настройки отображения таблицы")
        self.resize(560, 560)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # ---- 1. Font, Scale & Density ----
        box_font = QGroupBox("Шрифт, масштаб и плотность")
        f_lay = QFormLayout(box_font)
        f_lay.setSpacing(7)

        scale_row = QHBoxLayout()
        self.scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.scale_slider.setRange(85, 140)
        self.scale_slider.setSingleStep(5)
        self.scale_slider.setPageStep(10)
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(85, 140)
        self.scale_spin.setSingleStep(5)
        self.scale_spin.setSuffix(" %")
        self.scale_spin.setFixedWidth(82)
        self.scale_slider.valueChanged.connect(self.scale_spin.setValue)
        self.scale_spin.valueChanged.connect(self.scale_slider.setValue)
        scale_row.addWidget(self.scale_slider, 1)
        scale_row.addWidget(self.scale_spin)
        f_lay.addRow("Масштаб таблицы:", scale_row)

        font_row = QHBoxLayout()
        self.font_combo = QComboBox()
        self.font_combo.addItems(AVAILABLE_FONTS)
        self.chk_mono_num = QCheckBox("Моноширинный Consolas для «№»")
        font_row.addWidget(self.font_combo, 1)
        font_row.addWidget(self.chk_mono_num)
        f_lay.addRow("Шрифт:", font_row)

        dens_row = QHBoxLayout()
        self.density_combo = QComboBox()
        self.density_combo.addItem("Компактная", "compact")
        self.density_combo.addItem("Обычная", "normal")
        self.density_combo.addItem("Свободная", "comfortable")
        self.chk_word_wrap = QCheckBox("Перенос длинных строк")
        dens_row.addWidget(self.density_combo, 1)
        dens_row.addWidget(self.chk_word_wrap)
        f_lay.addRow("Плотность строк:", dens_row)

        self.grid_combo = QComboBox()
        for gid, glabel in GRID_STYLES:
            self.grid_combo.addItem(glabel, gid)
        f_lay.addRow("Линии сетки:", self.grid_combo)

        root.addWidget(box_font)

        # ---- 2. Day & Client Grouping Separators ----
        box_sep = QGroupBox("Разделение дней и клиентов")
        s_lay = QFormLayout(box_sep)
        s_lay.setSpacing(7)

        self.chk_day_gap = QCheckBox("Небольшой визуальный отступ между разными днями")
        s_lay.addRow("", self.chk_day_gap)

        self.client_sep_combo = QComboBox()
        for sid, slabel in CLIENT_SEP_STYLES:
            self.client_sep_combo.addItem(slabel, sid)
        s_lay.addRow("Разделение клиентов:", self.client_sep_combo)

        root.addWidget(box_sep)

        # ---- 3. Per-Column Visibility & Alignment ----
        box_cols = QGroupBox("Колонки: видимость и выравнивание текста")
        c_lay = QVBoxLayout(box_cols)

        self.cols_table = QTableWidget(len(self.headers), 3)
        self.cols_table.setHorizontalHeaderLabels(["Колонка", "Показать", "Выравнивание"])
        self.cols_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.cols_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.cols_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.cols_table.verticalHeader().setVisible(False)
        self.cols_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cols_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)

        self._vis_checks: List[QCheckBox] = []
        self._align_combos: List[QComboBox] = []

        for idx, title in enumerate(self.headers):
            item_name = QTableWidgetItem(title)
            self.cols_table.setItem(idx, 0, item_name)

            chk = QCheckBox()
            chk_wrap = QWidget_center(chk)
            self._vis_checks.append(chk)
            self.cols_table.setCellWidget(idx, 1, chk_wrap)

            cmb = QComboBox()
            cmb.addItem("Слева", "left")
            cmb.addItem("По центру", "center")
            cmb.addItem("Справа", "right")
            cmb.setMinimumWidth(120)
            self._align_combos.append(cmb)
            self.cols_table.setCellWidget(idx, 2, cmb)
            self.cols_table.setRowHeight(idx, 30)

        c_lay.addWidget(self.cols_table, 1)
        root.addWidget(box_cols, 1)

        # ---- Bottom Buttons ----
        bottom = QHBoxLayout()
        btn_reset = QPushButton("Сбросить по умолчанию")
        btn_reset.clicked.connect(self._reset_defaults)
        btn_apply = QPushButton("Применить")
        btn_apply.clicked.connect(self._apply_live)
        btn_ok = QPushButton("Сохранить")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.clicked.connect(self._save_and_close)
        btn_cancel = QPushButton("Отмена")
        btn_cancel.clicked.connect(self.reject)

        bottom.addWidget(btn_reset)
        bottom.addStretch()
        bottom.addWidget(btn_apply)
        bottom.addWidget(btn_ok)
        bottom.addWidget(btn_cancel)
        root.addLayout(bottom)

        self._load_into_ui(self.prefs)

    def _load_into_ui(self, prefs: Dict[str, Any]) -> None:
        self.scale_spin.setValue(int(prefs.get("scale_pct", 100)))
        f_idx = self.font_combo.findText(str(prefs.get("font_family", "Segoe UI")))
        self.font_combo.setCurrentIndex(f_idx if f_idx >= 0 else 0)
        self.chk_mono_num.setChecked(bool(prefs.get("mono_number", False)))

        d_idx = self.density_combo.findData(str(prefs.get("density", "normal")))
        self.density_combo.setCurrentIndex(d_idx if d_idx >= 0 else 1)
        self.chk_word_wrap.setChecked(bool(prefs.get("word_wrap", False)))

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
            a_idx = self._align_combos[idx].findData(a_val)
            self._align_combos[idx].setCurrentIndex(a_idx if a_idx >= 0 else 0)

    def collect_prefs(self) -> Dict[str, Any]:
        hidden = [i for i, cb in enumerate(self._vis_checks) if not cb.isChecked()]
        # Never allow hiding ALL columns
        if len(hidden) >= len(self.headers):
            hidden = []
        aligns = {str(i): str(cmb.currentData() or "left") for i, cmb in enumerate(self._align_combos)}
        return {
            "scale_pct": int(self.scale_spin.value()),
            "font_family": self.font_combo.currentText(),
            "mono_number": self.chk_mono_num.isChecked(),
            "density": str(self.density_combo.currentData() or "normal"),
            "grid_style": str(self.grid_combo.currentData() or "horizontal"),
            "word_wrap": self.chk_word_wrap.isChecked(),
            "day_gap": self.chk_day_gap.isChecked(),
            "client_sep": str(self.client_sep_combo.currentData() or "line"),
            "alignments": aligns,
            "hidden_columns": hidden,
        }

    def _reset_defaults(self) -> None:
        self._load_into_ui(default_table_prefs(is_search=self.is_search))

    def _apply_live(self) -> None:
        self.prefs = self.collect_prefs()
        self.prefs_applied.emit(deepcopy(self.prefs))

    def _save_and_close(self) -> None:
        self.prefs = self.collect_prefs()
        self.prefs_applied.emit(deepcopy(self.prefs))
        self.accept()


def QWidget_center(inner):
    from PySide6.QtWidgets import QWidget

    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(inner)
    return w
