"""LLTweaks: a staged, recoverable Linux boot configuration utility."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMainWindow

from lltweaks.window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LLTweaks")
    app.setOrganizationName("LLTweaks")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
