from datetime import datetime
from html import escape
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QMarginsF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPageLayout, QPainter, QPen, QPixmap, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.paths import get_app_dir
from app.version import APP_NAME, APP_VERSION


def make_info_circle_icon(size: int = 18, bg_hex: str = "#198744") -> QIcon:
    """Crisp circular 'i' info icon for the Online Tables guide button (Win7 & Win11 safe)."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(bg_hex))
    p.drawEllipse(2, 2, S - 4, S - 4)
    p.setPen(QColor("#FFFFFF"))
    f = QFont("Segoe UI", max(10, int(S * 0.56)))
    f.setBold(True)
    p.setFont(f)
    p.drawText(0, -1, S, S, int(Qt.AlignmentFlag.AlignCenter), "i")
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def build_setup_guide_html(robot_email: str = "") -> str:
    """
    Beginner-friendly, visually structured step-by-step guide for connecting Google Drive
    spreadsheets and setting up X-Service from scratch.
    """
    today_s = datetime.now().strftime("%d.%m.%Y")
    email_clean = str(robot_email or "").strip()
    if email_clean:
        email_block = (
            f"<div class='callout-ok'><b>Ваш текущий email робота (уже найден в credentials.json):</b><br>"
            f"<code>{escape(email_clean)}</code><br>"
            f"<span class='muted'>Просто выдайте этому адресу права «Редактор» на все таблицы Google Диска (Шаг 4).</span></div>"
        )
    else:
        email_block = (
            "<div class='callout-warn'><b>Ключ credentials.json пока не найден.</b> "
            "Начните с Шага 1 — создание ключа занимает около 5 минут и делается один раз на всю компанию.</div>"
        )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{
    font-family: "Segoe UI", Arial, sans-serif;
    color: #1C2833;
    font-size: 9.8pt;
    line-height: 1.45;
    margin: 0;
    padding: 4px 6px;
  }}
  .banner {{
    background-color: #145A32;
    color: #FFFFFF;
    padding: 14px 16px;
    border-radius: 6px;
    margin-bottom: 12px;
  }}
  .banner-title {{
    font-size: 15pt;
    font-weight: bold;
    margin-bottom: 3px;
  }}
  .banner-sub {{
    font-size: 9.2pt;
    color: #D4EFDF;
  }}
  h2 {{
    font-size: 11.4pt;
    color: #145A32;
    border-bottom: 1.5px solid #A9DFBF;
    padding-bottom: 3px;
    margin-top: 14px;
    margin-bottom: 7px;
  }}
  ol, ul {{
    margin-top: 4px;
    margin-bottom: 8px;
    padding-left: 20px;
  }}
  li {{
    margin-bottom: 4px;
  }}
  code {{
    font-family: Consolas, "Courier New", monospace;
    background-color: #EEF5F0;
    color: #145A32;
    padding: 1px 4px;
    font-size: 9pt;
  }}
  .callout-ok {{
    background-color: #EAFAF1;
    border: 1px solid #82E0AA;
    padding: 8px 11px;
    margin: 8px 0;
  }}
  .callout-warn {{
    background-color: #FEF9E7;
    border: 1px solid #F5B041;
    padding: 8px 11px;
    margin: 8px 0;
  }}
  .callout-err {{
    background-color: #FDEDEC;
    border: 1px solid #F1948A;
    padding: 8px 11px;
    margin: 8px 0;
    color: #78281F;
  }}
  .muted {{
    color: #566573;
    font-size: 8.8pt;
  }}
  table.ref {{
    width: 100%;
    border-collapse: collapse;
    margin: 8px 0;
    font-size: 9pt;
  }}
  table.ref th {{
    background-color: #145A32;
    color: #FFFFFF;
    text-align: left;
    padding: 5px 8px;
    border: 1px solid #1E8449;
  }}
  table.ref td {{
    padding: 5px 8px;
    border: 1px solid #CFD8DC;
    vertical-align: top;
  }}
  table.ref tr:nth-child(even) td {{
    background-color: #F7FAF8;
  }}
  .footer {{
    margin-top: 16px;
    padding-top: 6px;
    border-top: 1px solid #CFD8DC;
    font-size: 8.4pt;
    color: #7F8C8D;
  }}
</style>
</head>
<body>
  <div class="banner">
    <div class="banner-title">{escape(APP_NAME)} — Пошаговая инструкция подключения Google Диска</div>
    <div class="banner-sub">Подробное руководство с нуля для начинающего пользователя &nbsp;•&nbsp; Версия v{escape(APP_VERSION)} &nbsp;•&nbsp; {today_s}</div>
  </div>

  {email_block}

  <h2>Шаг 1. Создание ключа доступа Google (credentials.json)</h2>
  <p class="muted">Если файл <code>credentials.json</code> у вас уже есть — сразу переходите к Шагу 2.</p>
  <ol>
    <li>Откройте в браузере сайт <code>console.cloud.google.com</code> и войдите в любой аккаунт Google (рабочий или личный).</li>
    <li>Вверху слева нажмите на выбор проекта → <b>«Новый проект» (New Project)</b>, введите название <code>X-Service</code> и нажмите <b>Создать</b>.</li>
    <li>В левом меню откройте <b>APIs &amp; Services → Library (Библиотека)</b>, найдите в поиске <b>Google Sheets API</b> и нажмите <b>Включить (Enable)</b>.</li>
    <li>Откройте в левом меню <b>APIs &amp; Services → Credentials (Учётные данные)</b> → вверху нажмите <b>+ Create Credentials → Service Account (Сервисный аккаунт)</b>.</li>
    <li>Введите имя <code>xservice-bot</code>, нажмите <b>Create and Continue</b> → <b>Done</b>.</li>
    <li>В списке сервисных аккаунтов нажмите на созданный адрес вида <code>xservice-bot@...iam.gserviceaccount.com</code>.</li>
    <li>Перейдите на вкладку <b>Keys (Ключи)</b> → <b>Add Key → Create new key</b> → выберите <b>JSON</b> → <b>Create</b>. На компьютер скачается JSON-файл.</li>
    <li>Переименуйте скачанный файл в <code>credentials.json</code> и скопируйте его в папку с программой (рядом с <code>X-Service.exe</code>).</li>
  </ol>

  <h2>Шаг 2. Подготовка файлов на Google Диске</h2>
  <p>Откройте <code>drive.google.com</code> и подготовьте нужные файлы в одной папке (например, «X-Сервис»):</p>
  <table class="ref">
    <thead>
      <tr>
        <th width="26%">Таблица</th>
        <th width="42%">Для чего нужна</th>
        <th width="32%">Как создать на Google Диске</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><b>База X-Сервис</b><br><span class="muted">(Системная таблица)</span></td>
        <td>Хранит все служебные листы: Прайс, Справочники, Загруженность, Типографию, Счётчик, Профили и Рекорды. Рабочие файлы остаются чистыми!</td>
        <td>Нажмите <b>+ Создать → Google Таблицы</b>, назовите файл <code>База X-Сервис</code> и оставьте пустым.</td>
      </tr>
      <tr>
        <td><b>Таблицы картриджей</b><br><span class="muted">(по сотрудникам)</span></td>
        <td>Рабочие журналы заправки и ремонта картриджей (листы по годам: <code>2023</code>, <code>2027</code> и т. д.).</td>
        <td>Создайте новые Google Таблицы или загрузите ваши <code>.xlsx</code> и <b>обязательно сконвертируйте</b> (см. ниже).</td>
      </tr>
      <tr>
        <td><b>Принтеры</b><br><span class="muted">(ремонт техники)</span></td>
        <td>Журнал ремонта принтеров, МФУ и ПК (рабочий лист <code>Принтеры</code>, с 2027 года — <code>2027</code>).</td>
        <td>Загрузите ваш <code>Принтеры.xlsx</code> на Диск и сконвертируйте в формат Google Таблицы.</td>
      </tr>
    </tbody>
  </table>

  <div class="callout-err">
    <b>ВАЖНО! Конвертация Excel (.xlsx) в Google Таблицу:</b><br>
    Программа работает только с родными <b>Google Таблицами</b> (зелёный значок сетки без букв XLSX).
    Если вы загрузили файлы <code>.xlsx</code> на Google Диск:<br>
    1) Откройте каждый файл двойным кликом в браузере.<br>
    2) В верхнем меню нажмите <b>Файл → Сохранить как таблицу Google</b>.<br>
    3) Закройте старый <code>.xlsx</code> и используйте ссылку именно от новой Google Таблицы (старый <code>.xlsx</code> на Диске лучше удалить, чтобы не перепутать).
  </div>

  <h2>Шаг 3. Выдача прав «Редактор» роботу</h2>
  <ol>
    <li>Откройте программу X-Сервис → <b>Настройки и справочники → Таблицы</b>.</li>
    <li>В блоке ключа доступа нажмите <b>«Копировать email робота»</b>.</li>
    <li>На Google Диске откройте <b>каждую</b> таблицу (Базу X-Сервис, таблицы картриджей, Принтеры) → нажмите синюю/зелёную кнопку <b>«Настройки доступа» (Поделиться)</b> справа сверху.</li>
    <li>Вставьте скопированный email робота, выберите справа роль <b>«Редактор» (Editor)</b> (НЕ «Читатель»!), снимите галочку «Уведомить пользователей» и нажмите <b>Отправить / Поделиться</b>.</li>
  </ol>
  <div class="callout-warn">
    <b>Если программа пишет ошибку <code>APIError: [403]: The caller does not have permission</code></b> — значит, в одной из таблиц роботу не выдана роль <b>«Редактор»</b> или подключён неконвертированный <code>.xlsx</code>.
  </div>

  <h2>Шаг 4. Подключение таблиц в программе X-Сервис</h2>
  <ol>
    <li>Откройте <b>Настройки и справочники → Таблицы</b>. Для добавления и удаления таблиц программа один раз запросит пароль главного администратора (по умолчанию <code>55555</code>).</li>
    <li>В блоке <b>«Системная таблица — База X-Сервис»</b> нажмите <b>«Подключить Базу...»</b> и вставьте полную ссылку из адресной строки браузера на таблицу <code>База X-Сервис</code>.</li>
    <li>В блоке <b>«Онлайн-таблицы сотрудников (картриджи)»</b> нажмите <b>«+ Добавить таблицу»</b> для каждого файла, задайте имя вкладки и цвет.</li>
    <li>В блоке <b>«Таблица ремонта техники (Принтеры)»</b> нажмите <b>«Google Таблица...»</b> и вставьте ссылку на файл Принтеров.</li>
    <li>Нажмите <b>«Проверить связь»</b> в каждом блоке — везде должно появиться зелёное <b>«ОК»</b>.</li>
    <li>Перейдите на вкладку <b>«Рабочее место»</b>: проверьте <b>Активные листы</b> (например, Картриджи: <code>2023</code>, Принтеры: <code>Принтеры</code>), при необходимости включите галочку <b>автоперехода на «2027» с 01.01.2027</b> и задайте реальный стартовый номер счётчика.</li>
    <li>Нажмите <b>«Сохранить»</b> внизу окна настроек. Затем снова зайдите в <b>Таблицы → «Загрузить архивы из Google»</b>, чтобы подтянуть историю прошлых лет.</li>
  </ol>

  <h2>Шаг 5. Быстрый перенос настроек на остальные ПК офиса</h2>
  <p>На остальных компьютерах офиса <b>не нужно заново вводить ссылки или пересоздавать профили сотрудников</b>:</p>
  <ol>
    <li>Откройте на главном ПК <b>Настройки → Таблицы</b> и нажмите <b>«Разослать коллегам (LAN + облако)»</b>.</li>
    <li>Все включённые компьютеры в офисной сети автоматически получат новые ссылки и ключ доступа, сохранив свои имена, аватарки, чаты и масштаб экрана.</li>
    <li>Компьютеры, которые были выключены, подтянут реестр таблиц из облака при следующем запуске.</li>
  </ol>

  <h2>Шаг 6. Работа с локальными файлами Excel (без Google Диска)</h2>
  <p>В <b>Настройки → Таблицы → Блок 2 «Локальные файлы (Excel .xlsx)»</b> можно подключить любые локальные таблицы с компьютера (или создать новые). Программа сама прочитает 1-ю строку заголовков Excel и построит удобную шапку ввода с автоподстановкой клиентов, дат и подсчётом сумм. Все изменения сохраняются прямо в выбранный <code>.xlsx</code>.</p>

  <div class="footer">
    {escape(APP_NAME)} v{escape(APP_VERSION)} &nbsp;•&nbsp; Документ сформирован автоматически внутри программы. Можно распечатать или передать коллегам.
  </div>
</body>
</html>
"""


def _configure_a4_printer(printer: QPrinter) -> None:
    try:
        printer.setPageOrientation(QPageLayout.Orientation.Portrait)
        printer.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)
    except Exception:
        pass


def generate_setup_guide_pdf(output_path: Path, robot_email: str = "") -> Path:
    """Renders the step-by-step Google Drive setup guide directly into a real A4 PDF file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output_path))
    _configure_a4_printer(printer)

    doc = QTextDocument()
    doc.setHtml(build_setup_guide_html(robot_email=robot_email))
    doc.print_(printer)
    return output_path


class SetupGuidePreviewDialog(QDialog):
    """Fallback & optional in-app viewer for the Google Drive PDF guide."""

    def __init__(self, robot_email: str = "", pdf_path: Optional[Path] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._robot_email = str(robot_email or "").strip()
        self._pdf_path = pdf_path
        self._html = build_setup_guide_html(robot_email=self._robot_email)

        self.setWindowTitle("Инструкция: подключение Google Диска — X-Сервис")
        self.resize(820, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        browser = QTextBrowser()
        browser.setHtml(self._html)
        browser.setStyleSheet("QTextBrowser { background: #FFFFFF; border: 1px solid #CFD8DC; border-radius: 6px; }")
        root.addWidget(browser, 1)

        btns = QHBoxLayout()
        btn_save = QPushButton("Сохранить PDF как...")
        btn_save.clicked.connect(self._save_pdf_as)
        btn_print = QPushButton("Печать...")
        btn_print.clicked.connect(self._print_now)
        btn_close = QPushButton("Закрыть")
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)

        btns.addWidget(btn_save)
        btns.addWidget(btn_print)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        root.addLayout(btns)

    def _save_pdf_as(self) -> None:
        default_p = str(self._pdf_path or (get_app_dir() / "Инструкция_X-Сервис_Google.pdf"))
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Сохранить инструкцию в PDF", default_p, "PDF (*.pdf)"
        )
        if not path_str:
            return
        if not path_str.lower().endswith(".pdf"):
            path_str += ".pdf"
        try:
            out = generate_setup_guide_pdf(Path(path_str), robot_email=self._robot_email)
            QMessageBox.information(self, "PDF сохранён", f"Инструкция сохранена:\n{out}")
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить PDF:\n{exc}")

    def _print_now(self) -> None:
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        _configure_a4_printer(printer)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            doc = QTextDocument()
            doc.setHtml(self._html)
            doc.print_(printer)


def open_setup_guide_pdf(parent: Optional[QWidget] = None, robot_email: str = "") -> None:
    """
    Generates a fresh A4 PDF setup guide in the app folder and opens it directly in the system PDF viewer.
    If no system PDF viewer is available, seamlessly opens the built-in preview dialog.
    """
    target_pdf = get_app_dir() / "Инструкция_X-Сервис_Google.pdf"
    try:
        generate_setup_guide_pdf(target_pdf, robot_email=robot_email)
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target_pdf.resolve())))
        if opened:
            return
    except Exception:
        pass
    dlg = SetupGuidePreviewDialog(robot_email=robot_email, pdf_path=target_pdf, parent=parent)
    dlg.exec()
