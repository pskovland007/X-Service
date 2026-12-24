"""
Build-time converter: adapts PySide6 (Qt6) sources to PySide2 (Qt5) for Windows 7 x64.
Run ONLY inside the temporary GitHub Actions Windows 7 build job.
"""
import py_compile
import re
import sys
from pathlib import Path

SCOPED_ENUM_RE = re.compile(
    r"\b("
    r"Qt|QDialog|QDialogButtonBox|QEvent|QFrame|QHeaderView|QItemSelectionModel|"
    r"QLineEdit|QMessageBox|QPageLayout|QPageSize|QPainter|QPrintPreviewWidget|"
    r"QPrinter|QTableView|QTableWidget|QAbstractItemView|QAbstractSpinBox|"
    r"QFont|QSizePolicy|QPalette|QScrollBar|QTabBar|QToolButton|QCheckBox|"
    r"QSpinBox|QComboBox|QStyle|QCalendarWidget|QTextCursor"
    r")\.("
    r"AlignmentFlag|BrushStyle|ButtonSymbols|ContextMenuPolicy|CursorShape|ItemDataRole|Key|"
    r"KeyboardModifier|MouseButton|Orientation|PenStyle|TextFormat|"
    r"TextInteractionFlag|WindowState|WindowType|FocusPolicy|ScrollBarPolicy|"
    r"DialogCode|StandardButton|Type|Shape|Shadow|ResizeMode|SelectionFlag|"
    r"EchoMode|ButtonRole|Unit|PageSizeId|RenderHint|ViewMode|OutputFormat|"
    r"PrinterMode|ScrollHint|SelectionBehavior|SelectionMode|ScrollMode|EditTrigger|"
    r"Weight|Policy|ColorRole|ColorGroup|AspectRatioMode|TransformationMode|"
    r"CheckState|SortOrder|CaseSensitivity|GlobalColor|MatchFlag|WidgetAttribute|"
    r"TextFlag|TextElideMode|CompositionMode|PenCapStyle|PenJoinStyle|DayOfWeek|"
    r"VerticalHeaderFormat|StateFlag|ItemFlag|Icon|MoveOperation"
    r")\.([A-Za-z0-9_]+)\b"
)


def convert_text(src: str) -> str:
    txt = src

    # 1. Replace PySide6 -> PySide2
    txt = txt.replace("PySide6", "PySide2")

    # 2. Move QAction from PySide2.QtGui to PySide2.QtWidgets
    if "QAction" in txt and "PySide2.QtGui" in txt:
        # Remove QAction from single-line or multi-line QtGui import
        txt = re.sub(r"(from PySide2\.QtGui import [^\n]*?)\bQAction\s*,\s*", r"\1", txt)
        txt = re.sub(r"(from PySide2\.QtGui import [^\n]*?),\s*\bQAction\b", r"\1", txt)
        txt = re.sub(r"^\s*QAction,\s*\n", "", txt, flags=re.M)
        txt = re.sub(r"^from PySide2\.QtGui import QAction\s*\n", "", txt, flags=re.M)

        # Ensure QAction is imported from PySide2.QtWidgets
        if not re.search(r"from PySide2\.QtWidgets import [^;\n]*\bQAction\b", txt):
            if "from PySide2.QtWidgets import (" in txt:
                txt = txt.replace(
                    "from PySide2.QtWidgets import (",
                    "from PySide2.QtWidgets import (\n    QAction,",
                    1,
                )
            elif "from PySide2.QtWidgets import " in txt:
                txt = txt.replace(
                    "from PySide2.QtWidgets import ",
                    "from PySide2.QtWidgets import QAction, ",
                    1,
                )
            else:
                txt = "from PySide2.QtWidgets import QAction\n" + txt

    # 3. Flatten Qt6 scoped enums: QClass.EnumName.Value -> QClass.Value
    txt = SCOPED_ENUM_RE.sub(r"\1.\3", txt)

    # 4. PySide2 compatibility for .exec() -> .exec_()
    txt = re.sub(r"\.exec\(\)", ".exec_()", txt)
    txt = re.sub(r"\.exec\(([^)]+)\)", r".exec_(\1)", txt)

    return txt


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    targets = []
    main_py = root / "main.py"
    if main_py.exists():
        targets.append(main_py)
    app_dir = root / "app"
    if app_dir.exists():
        targets.extend(sorted(app_dir.rglob("*.py")))

    changed = 0
    for pf in targets:
        orig = pf.read_text(encoding="utf-8")
        conv = convert_text(orig)
        if conv != orig:
            pf.write_text(conv, encoding="utf-8")
            changed += 1
        py_compile.compile(str(pf), doraise=True)

    print(f"Converted {changed}/{len(targets)} files for Windows 7 (PySide2) and verified syntax.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
