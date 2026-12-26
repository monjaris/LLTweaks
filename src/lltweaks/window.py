from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from lltweaks.plymouth import PlymouthPage
from lltweaks.grub import GrubPage
from lltweaks.efi import EfiPage


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LLTweaks")
        self.resize(900, 600)

        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setFixedWidth(190)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(16, 24, 16, 16)
        title = QLabel("LLTweaks")
        nav.addWidget(title)
        self.stack = QStackedWidget()
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        palette = QApplication.palette()
        nav_text = palette.color(QPalette.ColorRole.ButtonText).name()
        selected_bg = palette.color(QPalette.ColorRole.Highlight).name()
        selected_text = palette.color(QPalette.ColorRole.HighlightedText).name()
        hover_bg = palette.color(QPalette.ColorRole.AlternateBase).name()
        border_color = palette.color(QPalette.ColorRole.Mid).name()
        nav_style = (
            f"QPushButton {{ color: {nav_text}; background: transparent; border: 1px solid transparent; "
            "border-radius: 7px; padding: 11px 14px; text-align: left; }}"
            f"QPushButton:hover {{ background: {hover_bg}; border-color: {border_color}; }}"
            f"QPushButton:checked {{ color: {selected_text}; background: {selected_bg}; "
            f"border-color: {selected_bg}; font-weight: 600; }}"
        )
        self.pages = {
            "Plymouth": PlymouthPage(),
            "GRUB": GrubPage(),
            "EFI": EfiPage(),
        }
        for name, page in self.pages.items():
            button = QPushButton(name)
            button.setCheckable(True)
            button.setStyleSheet(nav_style)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav_group.addButton(button)
            self.nav_buttons[name] = button
            button.clicked.connect(lambda _checked=False, n=name: self.show_page(n))
            nav.addWidget(button)
            self.stack.addWidget(page)
        self.nav_buttons["Plymouth"].setChecked(True)
        nav.addStretch(1)
        layout.addWidget(sidebar)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)

    @staticmethod
    def _placeholder(title: str, description: str) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(36, 32, 36, 32)
        heading = QLabel(title)
        body = QLabel(description)
        body.setWordWrap(True)
        box.addWidget(heading)
        box.addWidget(body)
        box.addStretch(1)
        return page

    def show_page(self, name: str) -> None:
        self.stack.setCurrentWidget(self.pages[name])
        self.nav_buttons[name].setChecked(True)
