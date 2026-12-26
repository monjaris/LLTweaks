from __future__ import annotations

import os
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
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

from lltweaks.system import backup_name, backups, review_and_run_script, run

GRUB_PATHS = (Path("/boot/grub/grub.cfg"), Path("/boot/grub2/grub.cfg"))


def find_grub_config() -> Path | None:
    for path in GRUB_PATHS:
        if path.is_file() and os.access(path, os.R_OK):
            return path
    return None


def _brace_depths(text: str) -> list[int]:
    depths = [0] * (len(text) + 1)
    depth = 0
    quote = ""
    escaped = False
    comment = False
    for index, char in enumerate(text):
        depths[index] = depth
        if comment:
            if char == "\n":
                comment = False
            continue
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in "'\"":
            quote = char
        elif char == "#":
            comment = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
    depths[len(text)] = depth
    return depths


def _closing_brace(text: str, opening: int) -> int:
    quote = ""
    escaped = False
    comment = False
    level = 0
    for index in range(opening, len(text)):
        char = text[index]
        if comment:
            if char == "\n":
                comment = False
            continue
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in "'\"":
            quote = char
        elif char == "#":
            comment = True
        elif char == "{":
            level += 1
        elif char == "}":
            level -= 1
            if level == 0:
                return index + 1
    return -1


@dataclass
class MenuNode:
    kind: str
    label: str
    start: int
    end: int
    parent: MenuNode | None = None


def _menu_blocks(text: str, *, top_level_only: bool = False) -> list[MenuNode]:
    depths = _brace_depths(text) if top_level_only else None
    declaration = re.compile(r"(?m)^[ \t]*(submenu|menuentry)\s+[^\n{]+")
    nodes: list[MenuNode] = []

    for match in declaration.finditer(text):
        start = text.rfind("\n", 0, match.start()) + 1
        if top_level_only and depths is not None and depths[start] != 0:
            continue

        line_end = text.find("\n", match.start())
        if line_end < 0:
            line_end = len(text)
        opening = text.find("{", match.start(), line_end)
        if opening < 0:
            continue

        closing = _closing_brace(text, opening)
        if closing < 0:
            continue
        header = text[match.start():opening]
        title = re.search(r"(?:submenu|menuentry)\s+(['\"])(.*?)\1", header)
        if title is None:
            continue

        block_end = text.find("\n", closing)
        if block_end < 0:
            block_end = len(text)
        else:
            block_end += 1
        nodes.append(MenuNode(match.group(1), title.group(2), start, block_end))

    if top_level_only:
        return nodes

    for node in nodes:
        containing_submenus = [
            candidate
            for candidate in nodes
            if candidate.kind == "submenu" and candidate.start < node.start < candidate.end
        ]
        if containing_submenus:
            node.parent = min(containing_submenus, key=lambda item: item.end - item.start)
    return nodes


def top_level_entries(text: str) -> list[tuple[str, str]]:
    """Return top-level menuentry/submenu labels with their exact source blocks."""
    return [
        (node.label, text[node.start:node.end])
        for node in _menu_blocks(text, top_level_only=True)
    ]


def menu_entry_choices(text: str) -> list[tuple[str, str]]:
    """Return menu entries with numeric GRUB paths, including submenu children."""
    nodes = _menu_blocks(text)
    children: dict[int | None, list[MenuNode]] = {}
    for node in nodes:
        parent_key = id(node.parent) if node.parent is not None else None
        children.setdefault(parent_key, []).append(node)
    for siblings in children.values():
        siblings.sort(key=lambda node: node.start)

    def path_for(node: MenuNode) -> str:
        parent_key = id(node.parent) if node.parent is not None else None
        index = children[parent_key].index(node)
        if node.parent is None:
            return str(index)
        return f"{path_for(node.parent)}>{index}"

    def label_path(node: MenuNode) -> list[str]:
        if node.parent is None:
            return [node.label]
        return label_path(node.parent) + [node.label]

    return [
        (" › ".join(label_path(node)), path_for(node))
        for node in sorted(nodes, key=lambda item: item.start)
        if node.kind == "menuentry"
    ]


def reorder_config(text: str, order: list[int]) -> str:
    blocks = _menu_blocks(text, top_level_only=True)
    matches = [(node.start, node.end) for node in blocks]
    if len(order) != len(matches) or sorted(order) != list(range(len(matches))):
        raise ValueError("Entry order does not match the current GRUB config.")
    if not matches:
        raise ValueError("No top-level GRUB entries were found.")
    chunks = [text[a:b] for a, b in matches]
    reordered = [chunks[i] for i in order]
    output: list[str] = []
    cursor = 0
    for start, end in matches:
        output.append(text[cursor:start])
        output.append(reordered.pop(0))
        cursor = end
    output.append(text[cursor:])
    return "".join(output)


def check_syntax(path: Path) -> tuple[bool, str]:
    checker = shutil.which("grub-script-check")
    if not checker:
        return False, "grub-script-check is not installed. Install GRUB tools before applying."
    command = [checker, str(path)]
    if not os.access(path, os.R_OK):
        return False, "File is not readable in this session."
    result = run(command, timeout=20)
    return result.returncode == 0, (result.stderr or result.stdout or "GRUB syntax is valid.").strip()


class GrubPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.config_path = find_grub_config()
        self.original_text = ""
        self.staged_path: Path | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 32, 36, 28)
        heading = QLabel("GRUB")
        self.path_label = QLabel(str(self.config_path) if self.config_path else "GRUB config not found")
        self.info = QLabel("Reorder the top-level entries. Apply validates the staged config before replacing the system file.")
        self.info.setWordWrap(True)
        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        system_palette = QApplication.palette()
        tab_bg = system_palette.color(QPalette.ColorRole.Button).name()
        tab_fg = system_palette.color(QPalette.ColorRole.ButtonText).name()
        active_bg = system_palette.color(QPalette.ColorRole.Highlight).name()
        active_fg = system_palette.color(QPalette.ColorRole.HighlightedText).name()
        pane_bg = system_palette.color(QPalette.ColorRole.Base).name()
        border = system_palette.color(QPalette.ColorRole.Mid).name()
        hover_bg = system_palette.color(QPalette.ColorRole.AlternateBase).name()
        self.tabs.setStyleSheet(
            f"QTabWidget::pane {{ background: {pane_bg}; border: 1px solid {border}; "
            "border-radius: 8px; top: -1px; }"
            f"QTabBar::tab {{ color: {tab_fg}; background: {tab_bg}; border: 1px solid {border}; "
            "border-bottom: 0; border-top-left-radius: 7px; border-top-right-radius: 7px; "
            "padding: 9px 18px; margin-right: 5px; min-width: 92px; }"
            f"QTabBar::tab:selected {{ color: {active_fg}; background: {active_bg}; "
            f"border-color: {active_bg}; font-weight: 600; margin-top: 0; }}"
            f"QTabBar::tab:!selected:hover {{ background: {hover_bg}; }}"
        )
        order_page = QWidget()
        order_layout = QVBoxLayout(order_page)
        order_layout.setContentsMargins(0, 8, 0, 0)
        self.table = QTableWidget(0, 1)
        self.table.setHorizontalHeaderLabels(["Boot entry"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        controls = QHBoxLayout()
        self.up = QPushButton("Move up")
        self.down = QPushButton("Move down")
        self.up.clicked.connect(lambda: self.move(-1))
        self.down.clicked.connect(lambda: self.move(1))
        controls.addWidget(self.up)
        controls.addWidget(self.down)
        controls.addStretch(1)
        self.recover_button = QPushButton("Recover backup")
        self.recover_button.clicked.connect(self.recover)
        self.apply_button = QPushButton("Apply order")
        self.apply_button.clicked.connect(self.apply)
        controls.addWidget(self.recover_button)
        controls.addWidget(self.apply_button)
        order_layout.addWidget(self.info)
        order_layout.addWidget(self.table, 1)
        order_layout.addLayout(controls)
        self.tabs.addTab(order_page, "Entry order")
        self.options_panel = GrubOptionsPanel()
        self.options_panel.config_changed.connect(self.load)
        self.tabs.addTab(self.options_panel, "GRUB options")
        layout.addWidget(heading)
        layout.addWidget(self.path_label)
        layout.addWidget(self.tabs, 1)
        self.load()

    def load(self) -> None:
        self.table.setRowCount(0)
        self.config_path = find_grub_config()
        if not self.config_path:
            self.info.setText("No readable GRUB config was found in /boot/grub or /boot/grub2.")
            self.apply_button.setEnabled(False)
            return
        self.path_label.setText(str(self.config_path))
        self.original_text = self.config_path.read_text(encoding="utf-8", errors="replace")
        entries = top_level_entries(self.original_text)
        for index, (label, _block) in enumerate(entries):
            self.table.insertRow(index)
            item = QTableWidgetItem(label)
            item.setData(256, index)
            self.table.setItem(index, 0, item)
        valid, detail = check_syntax(self.config_path)
        self.info.setText(f"{len(entries)} top-level entries · {detail}")
        self.apply_button.setEnabled(valid and bool(entries))
        self.recover_button.setEnabled(bool(backups("grub", self.config_path.name)))

    def move(self, delta: int) -> None:
        row = self.table.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.table.rowCount():
            return
        item = self.table.takeItem(row, 0)
        self.table.removeRow(row)
        self.table.insertRow(target)
        self.table.setItem(target, 0, item)
        self.table.selectRow(target)

    def _order(self) -> list[int]:
        return [self.table.item(row, 0).data(256) for row in range(self.table.rowCount())]

    def _stage_file(self) -> tuple[Path | None, str]:
        if not self.config_path:
            return None, "GRUB config not found."
        try:
            result = reorder_config(self.original_text, self._order())
        except ValueError as exc:
            return None, str(exc)
        fd, path = tempfile.mkstemp(prefix="lltweaks-grub-", suffix=".cfg")
        os.close(fd)
        staged = Path(path)
        staged.write_text(result, encoding="utf-8")
        valid, detail = check_syntax(staged)
        if not valid:
            staged.unlink(missing_ok=True)
            return None, f"Staged config failed grub-script-check: {detail}"
        self.staged_path = staged
        return staged, detail

    def apply(self) -> None:
        staged, detail = self._stage_file()
        if staged is None or not self.config_path:
            QMessageBox.warning(self, "Cannot apply GRUB order", detail)
            return
        backup = backup_name("grub", self.config_path.name)
        script = "\n".join([
            "set -e",
            f"cp --preserve=mode,timestamps {shlex.quote(str(self.config_path))} {shlex.quote(str(backup))}",
            f"grub-script-check {shlex.quote(str(staged))}",
            f"install -D -m 0600 {shlex.quote(str(staged))} {shlex.quote(str(self.config_path))}",
        ])
        result = review_and_run_script(self, "Review GRUB order commands", script)
        staged.unlink(missing_ok=True)
        if result is None:
            return
        if result.returncode:
            QMessageBox.critical(self, "GRUB apply failed", result.stderr or result.stdout or "The system file was not updated.")
            return
        self.load()
        QMessageBox.information(self, "GRUB updated", f"Config syntax passed and the new order was written. Backup: {backup}")

    def recover(self) -> None:
        if not self.config_path:
            return
        options = backups("grub", self.config_path.name)
        if not options:
            QMessageBox.information(self, "No backup", "No GRUB backup was found in /tmp/lltweaks/grub/.")
            return
        backup = options[0]
        script = "\n".join([
            "set -e",
            f"grub-script-check {shlex.quote(str(backup))}",
            f"install -D -m 0600 {shlex.quote(str(backup))} {shlex.quote(str(self.config_path))}",
        ])
        result = review_and_run_script(self, "Review GRUB recovery commands", script)
        if result is None:
            return
        if result.returncode:
            QMessageBox.critical(self, "Recovery failed", result.stderr or result.stdout)
            return
        self.load()
        QMessageBox.information(self, "Recovered", f"Restored {backup}.")


class GrubOptionsPanel(QWidget):
    config_changed = Signal()
    DEFAULTS = Path("/etc/default/grub")

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        hint = QLabel("Set common boot options here. Apply generates a temporary grub.cfg and checks its syntax before installation.")
        hint.setWordWrap(True)
        form = QFormLayout()
        self.timeout = QSpinBox()
        self.timeout.setRange(-1, 600)
        self.timeout.setSpecialValueText("Wait forever")
        self.timeout_style = QComboBox()
        self.timeout_style.addItems(["menu", "hidden", "countdown"])
        self.default_entry = QComboBox()
        self.kernel_args_default = QLineEdit()
        self.kernel_args_default.setPlaceholderText("quiet splash")
        self.kernel_args = QLineEdit()
        self.kernel_args.setPlaceholderText("Additional kernel parameters")
        self.graphics_mode = QLineEdit()
        self.graphics_mode.setPlaceholderText("auto, 1920x1080")
        self.theme_path = QLineEdit()
        self.theme_path.setReadOnly(True)
        theme_row = QHBoxLayout()
        theme_row.addWidget(self.theme_path, 1)
        choose_theme = QPushButton("Choose theme…")
        choose_theme.clicked.connect(self.choose_theme)
        clear_theme = QPushButton("Clear")
        clear_theme.clicked.connect(lambda: self.theme_path.clear())
        theme_row.addWidget(choose_theme)
        theme_row.addWidget(clear_theme)
        self.disable_os_prober = QCheckBox("Disable detection of other operating systems")
        self.disable_submenu = QCheckBox("Disable kernel submenu (show all kernels in the main menu)")
        self.disable_recovery = QCheckBox("Hide recovery entries")
        form.addRow("Menu timeout (seconds)", self.timeout)
        form.addRow("Timeout behavior", self.timeout_style)
        form.addRow("Default boot entry", self.default_entry)
        form.addRow("Default kernel parameters", self.kernel_args_default)
        form.addRow("Additional kernel parameters", self.kernel_args)
        form.addRow("Graphics mode", self.graphics_mode)
        form.addRow("Boot theme", theme_row)
        form.addRow("Other systems", self.disable_os_prober)
        form.addRow("Kernel submenu", self.disable_submenu)
        form.addRow("Recovery entries", self.disable_recovery)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        buttons = QHBoxLayout()
        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self.reload)
        self.recover_button = QPushButton("Recover options backup")
        self.recover_button.clicked.connect(self.recover)
        self.apply_button = QPushButton("Apply options")
        self.apply_button.clicked.connect(self.apply)
        buttons.addWidget(self.reload_button)
        buttons.addStretch(1)
        buttons.addWidget(self.recover_button)
        buttons.addWidget(self.apply_button)
        layout.addWidget(hint)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        self.reload()

    def reload(self) -> None:
        if not self.DEFAULTS.is_file() or not os.access(self.DEFAULTS, os.R_OK):
            self.setEnabled(False)
            self.apply_button.setEnabled(False)
            self.status.setText("/etc/default/grub is not readable in this session.")
            return
        text = self.DEFAULTS.read_text(encoding="utf-8", errors="replace")
        self.default_entry.clear()
        config_path = find_grub_config()
        if config_path:
            config_text = config_path.read_text(encoding="utf-8", errors="replace")
            for label, value in menu_entry_choices(config_text):
                self.default_entry.addItem(label, value)
        current_default = self._get(text, "GRUB_DEFAULT", "0")
        if self.default_entry.findData(current_default) < 0:
            self.default_entry.addItem(f"Current value: {current_default}", current_default)
        self.default_entry.addItem("Saved selection", "saved")
        self._select_data(self.default_entry, current_default)
        self.timeout.setValue(self._int_setting(text, "GRUB_TIMEOUT", 5))
        self._select_text(self.timeout_style, self._get(text, "GRUB_TIMEOUT_STYLE", "menu"))
        self.kernel_args_default.setText(self._get(text, "GRUB_CMDLINE_LINUX_DEFAULT", ""))
        self.kernel_args.setText(self._get(text, "GRUB_CMDLINE_LINUX", ""))
        self.graphics_mode.setText(self._get(text, "GRUB_GFXMODE", "auto"))
        self.theme_path.setText(self._get(text, "GRUB_THEME", ""))
        self.disable_os_prober.setChecked(self._truthy(self._get(text, "GRUB_DISABLE_OS_PROBER", "false")))
        self.disable_submenu.setChecked(self._truthy(self._get(text, "GRUB_DISABLE_SUBMENU", "false")))
        self.disable_recovery.setChecked(self._truthy(self._get(text, "GRUB_DISABLE_RECOVERY", "false")))
        self.apply_button.setEnabled(bool(shutil.which("grub-mkconfig")) and bool(shutil.which("grub-script-check")))
        self.status.setText("Options are loaded from /etc/default/grub. Choose controls above and apply when ready.")
        self.recover_button.setEnabled(any(path.with_suffix(".cfgref").is_file() for path in backups("grub", "grub.defaults")))

    @staticmethod
    def _get(text: str, key: str, default: str) -> str:
        for line in text.splitlines():
            match = re.match(rf"^\s*{re.escape(key)}\s*=\s*(.*)$", line)
            if match and not line.lstrip().startswith("#"):
                try:
                    values = shlex.split(match.group(1), comments=False, posix=True)
                    return values[0] if values else ""
                except ValueError:
                    return match.group(1).strip().strip("\"'")
        return default

    @staticmethod
    def _int_setting(text: str, key: str, default: int) -> int:
        try:
            return max(-1, min(600, int(GrubOptionsPanel._get(text, key, str(default)))))
        except ValueError:
            return default

    @staticmethod
    def _truthy(value: str) -> bool:
        return value.strip().lower() in {"true", "yes", "y", "1"}

    @staticmethod
    def _select_data(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        if index < 0 and value.isdigit():
            index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    @staticmethod
    def _select_text(combo: QComboBox, value: str) -> None:
        index = combo.findText(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def choose_theme(self) -> None:
        roots = [Path("/boot/grub/themes"), Path("/usr/share/grub/themes"), Path("/usr/share/GRUB/themes")]
        start = next((str(path) for path in roots if path.is_dir()), str(Path.home()))
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Choose a GRUB theme file",
            start,
            "GRUB theme files (theme.txt);;All files (*)",
        )
        if path:
            self.theme_path.setText(str(Path(path).resolve()))

    @staticmethod
    def _set(text: str, key: str, value: str) -> str:
        replacement = f"{key}={shlex.quote(value)}"
        pattern = re.compile(rf"^\s*{re.escape(key)}\s*=.*$", re.M)
        if pattern.search(text):
            return pattern.sub(lambda _match: replacement, text)
        if text and not text.endswith("\n"):
            text += "\n"
        return text + replacement + "\n"

    def _build_content(self) -> str:
        text = self.DEFAULTS.read_text(encoding="utf-8", errors="replace")
        settings = {
            "GRUB_TIMEOUT": str(self.timeout.value()),
            "GRUB_TIMEOUT_STYLE": self.timeout_style.currentText(),
            "GRUB_DEFAULT": str(self.default_entry.currentData()),
            "GRUB_CMDLINE_LINUX_DEFAULT": self.kernel_args_default.text().strip(),
            "GRUB_CMDLINE_LINUX": self.kernel_args.text().strip(),
            "GRUB_GFXMODE": self.graphics_mode.text().strip() or "auto",
            "GRUB_THEME": self.theme_path.text().strip(),
            "GRUB_DISABLE_OS_PROBER": "true" if self.disable_os_prober.isChecked() else "false",
            "GRUB_DISABLE_SUBMENU": "y" if self.disable_submenu.isChecked() else "false",
            "GRUB_DISABLE_RECOVERY": "true" if self.disable_recovery.isChecked() else "false",
        }
        for key, value in settings.items():
            text = self._set(text, key, value)
        return text

    def _generate_and_install(self, defaults_backup: Path, cfg_backup: Path, new_content: str) -> tuple[bool, str]:
        valid_defaults, detail = self._safe_defaults(new_content)
        if not valid_defaults:
            return False, detail
        fd, source_name = tempfile.mkstemp(prefix="lltweaks-grub-defaults-")
        os.close(fd)
        source = Path(source_name)
        generated = backup_name("grub", "generated").with_suffix(".cfg")
        try:
            source.write_text(new_content, encoding="utf-8")
            check = run(["/usr/bin/bash", "-n", str(source)], timeout=15)
            if check.returncode:
                return False, check.stderr or check.stdout or "GRUB defaults failed bash -n."
            target = find_grub_config()
            if not target:
                return False, "Could not find an existing GRUB config to regenerate."
            checker = shutil.which("grub-script-check") or "/usr/bin/grub-script-check"
            generator = shutil.which("grub-mkconfig") or "/usr/bin/grub-mkconfig"
            generation_commands = [
                f"install -D -m 0644 {shlex.quote(str(source))} {shlex.quote(str(self.DEFAULTS))}",
                f"bash -n {shlex.quote(str(self.DEFAULTS))}",
                f"{shlex.quote(generator)} -o {shlex.quote(str(generated))}",
                f"{shlex.quote(checker)} {shlex.quote(str(generated))}",
                f"install -D -m 0600 {shlex.quote(str(generated))} {shlex.quote(str(target))}",
            ]
            generation_condition = "if " + " && \\\n    ".join(generation_commands) + "; then"
            script = "\n".join([
                "set -e",
                f"cp --preserve=mode,timestamps {shlex.quote(str(self.DEFAULTS))} {shlex.quote(str(defaults_backup))}",
                f"cp --preserve=mode,timestamps {shlex.quote(str(target))} {shlex.quote(str(cfg_backup))}",
                generation_condition,
                f"    rm -f -- {shlex.quote(str(generated))}",
                "else",
                f"    cp --preserve=mode,timestamps {shlex.quote(str(defaults_backup))} {shlex.quote(str(self.DEFAULTS))}",
                f"    install -D -m 0600 {shlex.quote(str(cfg_backup))} {shlex.quote(str(target))}",
                f"    rm -f -- {shlex.quote(str(generated))}",
                "    exit 1",
                "fi",
            ])
            result = review_and_run_script(self, "Review GRUB options commands", script, timeout=300)
            if result is None:
                return False, "Cancelled."
            if result.returncode:
                return False, result.stderr or result.stdout or "GRUB update failed; the script attempted to restore the previous files."
            defaults_backup.with_suffix(".cfgref").write_text(cfg_backup.name, encoding="utf-8")
            return True, f"Options applied and generated grub.cfg passed grub-script-check. Backups: {defaults_backup}, {cfg_backup}"
        finally:
            source.unlink(missing_ok=True)

    @staticmethod
    def _safe_defaults(text: str) -> tuple[bool, str]:
        assignment = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"\n]*\"|'[^'\n]*'|[A-Za-z0-9_./,:=+ -]*)$")
        for line_number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if not assignment.fullmatch(stripped) or any(char in stripped for char in ("$", "`", "\\")):
                return False, f"Line {line_number} must be a simple KEY=value assignment or comment. Shell expansions and commands are blocked."
        return True, ""

    def apply(self) -> None:
        target = find_grub_config()
        if not target:
            QMessageBox.critical(self, "GRUB config not found", "Could not find an existing grub.cfg.")
            return
        theme = self.theme_path.text().strip()
        if theme and (not Path(theme).is_file() or Path(theme).name != "theme.txt"):
            QMessageBox.warning(self, "Invalid GRUB theme", "Choose an existing theme.txt file.")
            return
        defaults_backup = backup_name("grub", "grub.defaults")
        cfg_backup = backup_name("grub", target.name)
        ok, detail = self._generate_and_install(defaults_backup, cfg_backup, self._build_content())
        self.status.setText(detail)
        if not ok:
            if detail != "Cancelled.":
                QMessageBox.critical(self, "GRUB options apply failed", detail)
        else:
            QMessageBox.information(self, "GRUB options applied", detail)
            self.recover_button.setEnabled(True)
            self.config_changed.emit()

    def recover(self) -> None:
        choices = [path for path in backups("grub", "grub.defaults") if path.with_suffix(".cfgref").is_file()]
        if not choices:
            QMessageBox.information(self, "No paired backup", "No paired /etc/default/grub and grub.cfg snapshot was found.")
            return
        defaults_backup = choices[0]
        target = find_grub_config()
        if not target:
            QMessageBox.critical(self, "GRUB config not found", "Could not find an existing grub.cfg.")
            return
        try:
            cfg_name = defaults_backup.with_suffix(".cfgref").read_text(encoding="utf-8").strip()
        except OSError as exc:
            QMessageBox.critical(self, "Recovery failed", str(exc))
            return
        if not cfg_name or Path(cfg_name).name != cfg_name:
            QMessageBox.critical(self, "Recovery failed", "The paired GRUB config backup record is invalid.")
            return
        cfg_backup = defaults_backup.parent / cfg_name
        current_defaults = backup_name("grub", "grub.defaults")
        current_cfg = backup_name("grub", target.name)
        restore_commands = [
            f"grub-script-check {shlex.quote(str(cfg_backup))}",
            f"install -D -m 0644 {shlex.quote(str(defaults_backup))} {shlex.quote(str(self.DEFAULTS))}",
            f"install -D -m 0600 {shlex.quote(str(cfg_backup))} {shlex.quote(str(target))}",
        ]
        restore_condition = "if " + " && \\\n    ".join(restore_commands) + "; then"
        script = "\n".join([
            "set -e",
            f"cp --preserve=mode,timestamps {shlex.quote(str(self.DEFAULTS))} {shlex.quote(str(current_defaults))}",
            f"cp --preserve=mode,timestamps {shlex.quote(str(target))} {shlex.quote(str(current_cfg))}",
            restore_condition,
            "    :",
            "else",
            f"    cp --preserve=mode,timestamps {shlex.quote(str(current_defaults))} {shlex.quote(str(self.DEFAULTS))}",
            f"    install -D -m 0600 {shlex.quote(str(current_cfg))} {shlex.quote(str(target))}",
            "    exit 1",
            "fi",
        ])
        result = review_and_run_script(self, "Review GRUB recovery commands", script, timeout=180)
        if result is None:
            return
        if result.returncode:
            QMessageBox.critical(self, "Recovery failed", result.stderr or result.stdout or "Could not restore the paired backups.")
            return
        self.reload()
        self.status.setText(f"Restored the paired defaults and config snapshot from {defaults_backup.name}.")
        self.config_changed.emit()
        QMessageBox.information(self, "GRUB options recovered", self.status.text())
