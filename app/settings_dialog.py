from typing import Any, Dict, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig, extract_spreadsheet_id
from app.sheets_api import SheetsClient


class TableEditDialog(QDialog):
    def __init__(self, name: str = "", url: str = "", is_main: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Подключение Google Таблицы")
        self.resize(520, 180)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("Например: Костя или Дэн")
        self.url_edit = QLineEdit(url)
        self.url_edit.setPlaceholderText(
            "Вставьте полную ссылку на Google Таблицу (https://docs.google.com/spreadsheets/d/...)"
        )
        self.main_chk = QCheckBox("Главная таблица (хранит единый счётчик № и общие списки)")
        self.main_chk.setChecked(is_main)

        form.addRow("Название файла:", self.name_edit)
        form.addRow("Ссылка / ID:", self.url_edit)
        form.addRow("", self.main_chk)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите название файла (например, Костя).")
            return
        sid = extract_spreadsheet_id(self.url_edit.text())
        if not sid:
            QMessageBox.warning(
                self,
                "Проверка",
                "Не удалось распознать ID Google Таблицы. Скопируйте ссылку из адресной строки браузера.",
            )
            return
        self.accept()

    def get_result(self) -> Dict[str, Any]:
        url = self.url_edit.text().strip()
        return {
            "name": self.name_edit.text().strip(),
            "url": url,
            "spreadsheet_id": extract_spreadsheet_id(url),
            "is_main": self.main_chk.isChecked(),
        }


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, sheets_client: SheetsClient, parent=None):
        super().__init__(parent)
        self.config = config
        self.sheets = sheets_client
        self.tables_draft: List[Dict[str, Any]] = config.get_tables()

        self.setWindowTitle("Настройки X-Сервис")
        self.resize(700, 520)

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        tab_google = QWidget()
        t1_layout = QVBoxLayout(tab_google)

        cred_box = QGroupBox("Ключ доступа Google (credentials.json)")
        cred_lay = QVBoxLayout(cred_box)

        row_cred = QHBoxLayout()
        self.cred_edit = QLineEdit(str(config.get("credentials_path", "credentials.json")))
        btn_browse = QPushButton("Выбрать файл...")
        btn_browse.clicked.connect(self._browse_cred)
        row_cred.addWidget(self.cred_edit)
        row_cred.addWidget(btn_browse)
        cred_lay.addLayout(row_cred)

        row_email = QHBoxLayout()
        self.email_label = QLabel()
        self.email_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        btn_copy_email = QPushButton("Копировать email робота")
        btn_copy_email.clicked.connect(self._copy_email)
        row_email.addWidget(self.email_label, 1)
        row_email.addWidget(btn_copy_email)
        cred_lay.addLayout(row_email)
        t1_layout.addWidget(cred_box)

        tbl_box = QGroupBox("Подключённые Google Таблицы сотрудников")
        tbl_lay = QVBoxLayout(tbl_box)

        self.tbl_widget = QTableWidget(0, 3)
        self.tbl_widget.setHorizontalHeaderLabels(["Название", "ID таблицы", "Главная"])
        self.tbl_widget.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_widget.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_widget.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_widget.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_widget.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl_lay.addWidget(self.tbl_widget)

        btn_row = QHBoxLayout()
        btn_add = QPushButton("+ Добавить таблицу")
        btn_edit = QPushButton("Изменить")
        btn_del = QPushButton("Удалить")
        btn_test = QPushButton("Проверить связь")
        btn_add.clicked.connect(self._add_table)
        btn_edit.clicked.connect(self._edit_table)
        btn_del.clicked.connect(self._del_table)
        btn_test.clicked.connect(self._test_connections)
        btn_row.addWidget(btn_add)
        btn_row.addWidget(btn_edit)
        btn_row.addWidget(btn_del)
        btn_row.addStretch()
        btn_row.addWidget(btn_test)
        tbl_lay.addLayout(btn_row)
        t1_layout.addWidget(tbl_box, 1)

        tabs.addTab(tab_google, "Google Таблицы")

        tab_work = QWidget()
        t2_layout = QVBoxLayout(tab_work)

        form = QFormLayout()

        master_row = QHBoxLayout()
        self.master_combo = QComboBox()
        self.master_combo.addItems(list(config.get("masters") or ["Костя", "Дэн"]))
        cur_master = str(config.get("current_master", "Костя"))
        idx = self.master_combo.findText(cur_master)
        if idx >= 0:
            self.master_combo.setCurrentIndex(idx)
        btn_add_master = QPushButton("+ Добавить")
        btn_add_master.clicked.connect(self._add_master)
        master_row.addWidget(self.master_combo, 1)
        master_row.addWidget(btn_add_master)
        form.addRow("Мастер на этом ПК:", master_row)

        self.year_edit = QLineEdit(str(config.get("active_year", "2027")))
        self.year_edit.setMaximumWidth(120)
        form.addRow("Активный лист (год):", self.year_edit)

        self.sync_spin = QSpinBox()
        self.sync_spin.setRange(15, 600)
        self.sync_spin.setSuffix(" сек.")
        self.sync_spin.setValue(int(config.get("sync_interval_sec", 45)))
        self.sync_spin.setMaximumWidth(140)
        form.addRow("Автообновление листа:", self.sync_spin)

        counter_row = QHBoxLayout()
        self.counter_spin = QSpinBox()
        self.counter_spin.setRange(1, 9_999_999)
        self.counter_spin.setValue(int(config.get("counter_start", 38082)))
        self.counter_spin.setMaximumWidth(150)
        btn_apply_counter = QPushButton("Записать № в Google Таблицу")
        btn_apply_counter.clicked.connect(self._push_counter)
        counter_row.addWidget(self.counter_spin)
        counter_row.addWidget(btn_apply_counter)
        counter_row.addStretch()
        form.addRow("Следующий единый №:", counter_row)

        pwd_row = QHBoxLayout()
        self.pwd_edit = QLineEdit(str(config.get("price_password", "1234")))
        self.pwd_edit.setEchoMode(QLineEdit.Password)
        self.pwd_edit.setMaximumWidth(180)
        chk_show_pwd = QCheckBox("Показать")
        chk_show_pwd.toggled.connect(
            lambda checked: self.pwd_edit.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password
            )
        )
        pwd_row.addWidget(self.pwd_edit)
        pwd_row.addWidget(chk_show_pwd)
        pwd_row.addStretch()
        form.addRow("Пароль на прайс:", pwd_row)

        t2_layout.addLayout(form)
        t2_layout.addStretch()

        tabs.addTab(tab_work, "Рабочее место и счётчик")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(self._save_and_close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._refresh_email_label()
        self._refresh_table_list()

    def _refresh_email_label(self) -> None:
        self.config.set("credentials_path", self.cred_edit.text().strip(), autosave=False)
        email = self.config.read_service_account_email()
        if email:
            self.email_label.setText(f"Email робота: <b>{email}</b>")
            self.email_label.setStyleSheet("color: #145A32;")
        else:
            self.email_label.setText("Файл credentials.json пока не найден или повреждён.")
            self.email_label.setStyleSheet("color: #B03A2E;")

    def _browse_cred(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите credentials.json", "", "JSON файлы (*.json);;Все файлы (*.*)"
        )
        if path:
            self.cred_edit.setText(path)
            self._refresh_email_label()

    def _copy_email(self) -> None:
        self.config.set("credentials_path", self.cred_edit.text().strip(), autosave=False)
        email = self.config.read_service_account_email()
        if email:
            QApplication.clipboard().setText(email)
            QMessageBox.information(self, "Скопировано", f"Адрес скопирован в буфер:\n{email}")
        else:
            QMessageBox.warning(self, "Нет ключа", "Сначала выберите корректный credentials.json.")

    def _refresh_table_list(self) -> None:
        self.tbl_widget.setRowCount(len(self.tables_draft))
        for i, item in enumerate(self.tables_draft):
            self.tbl_widget.setItem(i, 0, QTableWidgetItem(item["name"]))
            self.tbl_widget.setItem(i, 1, QTableWidgetItem(item["spreadsheet_id"]))
            self.tbl_widget.setItem(i, 2, QTableWidgetItem("★ Да" if item.get("is_main") else ""))

    def _set_single_main(self, main_index: int) -> None:
        for i, item in enumerate(self.tables_draft):
            item["is_main"] = i == main_index

    def _add_table(self) -> None:
        dlg = TableEditDialog(is_main=(len(self.tables_draft) == 0), parent=self)
        if dlg.exec() == QDialog.Accepted:
            res = dlg.get_result()
            self.tables_draft.append(res)
            if res["is_main"]:
                self._set_single_main(len(self.tables_draft) - 1)
            self._refresh_table_list()

    def _edit_table(self) -> None:
        row = self.tbl_widget.currentRow()
        if row < 0 or row >= len(self.tables_draft):
            return
        cur = self.tables_draft[row]
        dlg = TableEditDialog(cur["name"], cur["url"], cur.get("is_main", False), parent=self)
        if dlg.exec() == QDialog.Accepted:
            res = dlg.get_result()
            self.tables_draft[row] = res
            if res["is_main"]:
                self._set_single_main(row)
            self._refresh_table_list()

    def _del_table(self) -> None:
        row = self.tbl_widget.currentRow()
        if row < 0 or row >= len(self.tables_draft):
            return
        self.tables_draft.pop(row)
        if self.tables_draft and not any(t.get("is_main") for t in self.tables_draft):
            self.tables_draft[0]["is_main"] = True
        self._refresh_table_list()

    def _add_master(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый сотрудник", "Введите имя сотрудника:")
        if ok and name.strip():
            clean = name.strip()
            if self.master_combo.findText(clean) < 0:
                self.master_combo.addItem(clean)
            self.master_combo.setCurrentText(clean)

    def _test_connections(self) -> None:
        self._apply_draft_to_config(save=False)
        self.sheets.reset_client()
        if not self.tables_draft:
            QMessageBox.information(self, "Проверка", "Добавьте хотя бы одну Google Таблицу.")
            return
        lines = []
        for t in self.tables_draft:
            ok, msg = self.sheets.test_connection(t)
            prefix = "✅" if ok else "❌"
            lines.append(f"{prefix} {t['name']}: {msg}")
        QMessageBox.information(self, "Результат проверки", "\n\n".join(lines))

    def _push_counter(self) -> None:
        self._apply_draft_to_config(save=False)
        self.sheets.reset_client()
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            QMessageBox.warning(self, "Нет таблицы", "Сначала добавьте хотя бы одну Google Таблицу.")
            return
        val = self.counter_spin.value()
        try:
            self.sheets.set_counter_value(main_tbl, val)
            QMessageBox.information(
                self,
                "Счётчик обновлён",
                f"Единый счётчик в главной таблице «{main_tbl['name']}» установлен на {val}.",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка", str(exc))

    def _apply_draft_to_config(self, save: bool = True) -> None:
        masters = [self.master_combo.itemText(i) for i in range(self.master_combo.count())]
        self.config.set("credentials_path", self.cred_edit.text().strip() or "credentials.json", autosave=False)
        self.config.set("tables", self.tables_draft, autosave=False)
        self.config.set("masters", masters, autosave=False)
        self.config.set("current_master", self.master_combo.currentText().strip(), autosave=False)
        self.config.set("active_year", self.year_edit.text().strip() or "2027", autosave=False)
        self.config.set("sync_interval_sec", int(self.sync_spin.value()), autosave=False)
        self.config.set("counter_start", int(self.counter_spin.value()), autosave=False)
        self.config.set("price_password", self.pwd_edit.text().strip() or "1234", autosave=False)
        if save:
            self.config.save()

    def _save_and_close(self) -> None:
        self._apply_draft_to_config(save=True)
        self.sheets.reset_client()
        self.accept()
