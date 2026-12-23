from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from backend.config import ensure_workspace, load_settings  # noqa: E402
from desktop.main_window import APP_ICON, MainWindow  # noqa: E402
from desktop.theme import init_theme  # noqa: E402


def main() -> int:
    if sys.platform == "win32":
        # Group our windows under the application icon, separately from Python.
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("CATIAgent.Desktop")
    ensure_workspace()
    app = QApplication(sys.argv)
    settings = load_settings()["app"]
    app.setApplicationName(settings["name"])
    app.setWindowIcon(QIcon(str(APP_ICON)))
    init_theme(app, settings["theme"])
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
