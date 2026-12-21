from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

from PySide6.QtWidgets import QApplication  # noqa: E402

from backend.config import ensure_workspace  # noqa: E402
from desktop.main_window import MainWindow  # noqa: E402
from desktop.theme import DARK_AVIATION_QSS  # noqa: E402


def main() -> int:
    ensure_workspace()
    app = QApplication(sys.argv)
    app.setApplicationName("WingMind")
    app.setStyleSheet(DARK_AVIATION_QSS)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
