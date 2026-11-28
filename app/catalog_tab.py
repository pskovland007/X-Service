from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB
from app.config import AppConfig


class ModelEditDialog(QDialog):
    def __init__(self, model_name: str = "", is_inkjet: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Карточка модели картриджа")
        self.resize(380, 140)
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(model_name)
        self.name_edit.setPlaceholderText("Например: HP 85A или Canon PG-445")
        self.type_combo = QComboBox()
        self.type_combo.addItem("Лазерный (с №)", False)
        self.type_combo.addItem("Струйный (без №)", True)
        self.type_combo.setCurrentIndex(1 if is_inkjet else 0)

        form.addRow("Модель:", self.name_edit)
        form.addRow("Тип картриджа:", self.type_combo)
        lay.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._check)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _check(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Введите название модели.")
            return
        self.accept()

    def values(self):
        return self.name_edit.text().strip(), bool(self.type_combo.currentData())


class CatalogTab(QWidget):
    """'Справочники' widget (inside Settings): Models, Clients, and Toners."""

    catalog_changed = Signal()
    toners_changed = Signal()

    def __init__(self, cache_db: CacheDB, config: AppConfig, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self.config = config
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)

        hint = QLabel(
            "Справочники моделей картриджей (тип <b>Лазерный / Струйный</b>), клиентов и <b>тонеров</b>. "
            "Модели и клиенты заполняются автоматически из ваших таблиц и архивов, популярные показываются сверху."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #566573;")
        root.addWidget(hint)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---- 1. Models ----
        models_box = QGroupBox("Модели картриджей")
        m_lay = QVBoxLayout(models_box)

        m_top = QHBoxLayout()
        self.model_search = QLineEdit()
        self.model_search.setPlaceholderText("Поиск модели...")
        self.model_search.setClearButtonEnabled(True)
        self.model_search.textChanged.connect(self._refresh_models)
        self.model_count_lbl = QLabel("0")
        self.model_count_lbl.setStyleSheet("color: #566573;")
        m_top.addWidget(self.model_search, 1)
        m_top.addWidget(self.model_count_lbl)
        m_lay.addLayout(m_top)

        self.models_table = QTableWidget(0, 2)
        self.models_table.setHorizontalHeaderLabels(["Модель", "Тип"])
        self.models_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.models_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.models_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.models_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.models_table.setAlternatingRowColors(True)
        self.models_table.doubleClicked.connect(self._edit_model)
        m_lay.addWidget(self.models_table, 1)

        m_btns = QHBoxLayout()
        btn_m_add = QPushButton("+")
        btn_m_add.setToolTip("Добавить модель")
        btn_m_add.setFixedWidth(30)
        btn_m_toggle = QPushButton("Лазер ↔ Стр.")
        btn_m_edit = QPushButton("Изм.")
        btn_m_del = QPushButton("Удал.")
        btn_m_add.clicked.connect(self._add_model)
        btn_m_toggle.clicked.connect(self._toggle_model_type)
        btn_m_edit.clicked.connect(self._edit_model)
        btn_m_del.clicked.connect(self._delete_model)
        m_btns.addWidget(btn_m_add)
        m_btns.addWidget(btn_m_toggle)
        m_btns.addWidget(btn_m_edit)
        m_btns.addWidget(btn_m_del)
        m_lay.addLayout(m_btns)

        # ---- 2. Clients ----
        orgs_box = QGroupBox("Клиенты")
        o_lay = QVBoxLayout(orgs_box)

        o_top = QHBoxLayout()
        self.org_search = QLineEdit()
        self.org_search.setPlaceholderText("Поиск клиента...")
        self.org_search.setClearButtonEnabled(True)
        self.org_search.textChanged.connect(self._refresh_orgs)
        self.org_count_lbl = QLabel("0")
        self.org_count_lbl.setStyleSheet("color: #566573;")
        o_top.addWidget(self.org_search, 1)
        o_top.addWidget(self.org_count_lbl)
        o_lay.addLayout(o_top)

        self.orgs_list = QListWidget()
        self.orgs_list.setAlternatingRowColors(True)
        self.orgs_list.doubleClicked.connect(self._rename_org)
        o_lay.addWidget(self.orgs_list, 1)

        o_btns = QHBoxLayout()
        btn_o_add = QPushButton("+ Добавить")
        btn_o_ren = QPushButton("Изм.")
        btn_o_del = QPushButton("Удал.")
        btn_o_add.clicked.connect(self._add_org)
        btn_o_ren.clicked.connect(self._rename_org)
        btn_o_del.clicked.connect(self._delete_org)
        o_btns.addWidget(btn_o_add)
        o_btns.addWidget(btn_o_ren)
        o_btns.addWidget(btn_o_del)
        o_btns.addStretch()
        o_lay.addLayout(o_btns)

        # ---- 3. Toners (moved here from "+" button in form!) ----
        toners_box = QGroupBox("Тонеры")
        t_lay = QVBoxLayout(toners_box)

        self.toners_list = QListWidget()
        self.toners_list.setAlternatingRowColors(True)
        self.toners_list.doubleClicked.connect(self._rename_toner)
        t_lay.addWidget(self.toners_list, 1)

        t_btns = QHBoxLayout()
        btn_t_add = QPushButton("+ Добавить")
        btn_t_ren = QPushButton("Изм.")
        btn_t_del = QPushButton("Удал.")
        btn_t_add.clicked.connect(self._add_toner)
        btn_t_ren.clicked.connect(self._rename_toner)
        btn_t_del.clicked.connect(self._delete_toner)
        t_btns.addWidget(btn_t_add)
        t_btns.addWidget(btn_t_ren)
        t_btns.addWidget(btn_t_del)
        t_lay.addLayout(t_btns)

        splitter.addWidget(models_box)
        splitter.addWidget(orgs_box)
        splitter.addWidget(toners_box)
        splitter.setSizes([310, 310, 190])
        root.addWidget(splitter, 1)

    def refresh_all(self) -> None:
        self._refresh_models()
        self._refresh_orgs()
        self._refresh_toners()

    def _refresh_models(self) -> None:
        q = self.model_search.text().strip().lower()
        all_models = self.cache_db.get_all_models(by_frequency=True)
        filtered = [(m, ink) for m, ink in all_models if not q or q in m.lower()]
        self.models_table.setRowCount(len(filtered))
        for i, (m, ink) in enumerate(filtered):
            item_m = QTableWidgetItem(m)
            item_m.setData(Qt.ItemDataRole.UserRole, int(ink))
            item_t = QTableWidgetItem("Струйный" if ink else "Лазерный")
            self.models_table.setItem(i, 0, item_m)
            self.models_table.setItem(i, 1, item_t)
        self.model_count_lbl.setText(f"{len(filtered)} / {len(all_models)}")

    def _refresh_orgs(self) -> None:
        q = self.org_search.text().strip().lower()
        all_orgs = self.cache_db.get_all_orgs(by_frequency=True)
        filtered = [o for o in all_orgs if not q or q in o.lower()]
        self.orgs_list.clear()
        self.orgs_list.addItems(filtered)
        self.org_count_lbl.setText(f"{len(filtered)} / {len(all_orgs)}")

    def _refresh_toners(self) -> None:
        self.toners_list.clear()
        self.toners_list.addItems(list(self.config.get("toners") or []))

    def _add_model(self) -> None:
        dlg = ModelEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name, is_ink = dlg.values()
            self.cache_db.upsert_model(name, is_ink)
            self._refresh_models()
            self.catalog_changed.emit()

    def _edit_model(self) -> None:
        row = self.models_table.currentRow()
        if row < 0:
            return
        old_name = self.models_table.item(row, 0).text()
        old_ink = bool(self.models_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        dlg = ModelEditDialog(old_name, old_ink, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            new_name, new_ink = dlg.values()
            self.cache_db.rename_model(old_name, new_name, new_ink)
            self._refresh_models()
            self.catalog_changed.emit()

    def _toggle_model_type(self) -> None:
        row = self.models_table.currentRow()
        if row < 0:
            return
        name = self.models_table.item(row, 0).text()
        old_ink = bool(self.models_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        self.cache_db.upsert_model(name, not old_ink)
        self._refresh_models()
        self.catalog_changed.emit()

    def _delete_model(self) -> None:
        row = self.models_table.currentRow()
        if row < 0:
            return
        name = self.models_table.item(row, 0).text()
        if QMessageBox.question(self, "Удалить модель", f"Удалить модель «{name}» из справочника?") == QMessageBox.StandardButton.Yes:
            self.cache_db.delete_model(name)
            self._refresh_models()
            self.catalog_changed.emit()

    def _add_org(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый клиент", "Название организации / клиента:")
        if ok and name.strip():
            self.cache_db.upsert_org(name.strip())
            self._refresh_orgs()
            self.catalog_changed.emit()

    def _rename_org(self) -> None:
        item = self.orgs_list.currentItem()
        if not item:
            return
        old_name = item.text()
        new_name, ok = QInputDialog.getText(self, "Переименовать клиента", "Новое название:", text=old_name)
        if ok and new_name.strip():
            self.cache_db.rename_org(old_name, new_name.strip())
            self._refresh_orgs()
            self.catalog_changed.emit()

    def _delete_org(self) -> None:
        item = self.orgs_list.currentItem()
        if not item:
            return
        name = item.text()
        if QMessageBox.question(self, "Удалить клиента", f"Удалить «{name}» из справочника?") == QMessageBox.StandardButton.Yes:
            self.cache_db.delete_org(name)
            self._refresh_orgs()
            self.catalog_changed.emit()

    def _add_toner(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый тонер", "Название тонера:")
        if ok and name.strip():
            self.config.add_unique_list_item("toners", name.strip())
            self._refresh_toners()
            self.catalog_changed.emit()
            self.toners_changed.emit()

    def _rename_toner(self) -> None:
        item = self.toners_list.currentItem()
        if not item:
            return
        old_name = item.text()
        new_name, ok = QInputDialog.getText(self, "Изменить тонер", "Новое название:", text=old_name)
        if ok and new_name.strip():
            self.config.rename_list_item("toners", old_name, new_name.strip())
            self._refresh_toners()
            self.catalog_changed.emit()
            self.toners_changed.emit()

    def _delete_toner(self) -> None:
        item = self.toners_list.currentItem()
        if not item:
            return
        name = item.text()
        if QMessageBox.question(self, "Удалить тонер", f"Удалить тонер «{name}» из списка?") == QMessageBox.StandardButton.Yes:
            self.config.delete_list_item("toners", name)
            self._refresh_toners()
            self.catalog_changed.emit()
            self.toners_changed.emit()
