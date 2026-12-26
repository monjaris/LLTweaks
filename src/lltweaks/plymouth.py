from __future__ import annotations

import shutil
import shlex
from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QComboBox,
    QVBoxLayout,
    QWidget,
)

from lltweaks.system import BACKUP_ROOT, backup_name, backups, review_and_run_script, run

CONFIG = Path("/etc/plymouth/plymouthd.conf")
THEME_ROOTS = (Path("/usr/share/plymouth/themes"), Path("/usr/lib/plymouth/themes"))


def theme_tool() -> str | None:
    return shutil.which("plymouth-set-default-theme")


def list_themes() -> list[str]:
    tool = theme_tool()
    if not tool:
        return []
    result = run([tool, "--list"])
    themes = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not themes:
        for root in THEME_ROOTS:
            if root.is_dir():
                themes.extend(folder.name for folder in root.iterdir() if folder.is_dir() and any(folder.glob("*.plymouth")))
    return sorted(set(themes), key=str.casefold)


def current_theme() -> str:
    tool = theme_tool()
    if not tool:
        return "Plymouth utility not installed"
    result = run([tool])
    value = result.stdout.strip().splitlines()
    return value[0] if value else "Unknown"


def _safe_theme_name(value: str) -> bool:
    return bool(value) and all(char.isalnum() or char in "._-" for char in value)


class PlymouthPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.staged: tuple[str, object] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 32, 36, 28)
        heading = QLabel("Plymouth")
        intro = QLabel("Choose and preview your boot splash theme. Changes are staged until you apply them.")
        intro.setWordWrap(True)
        form = QFormLayout()
        self.current = QLabel(current_theme())
        self.combo = QComboBox()
        self.reload_themes()
        form.addRow("Active theme", self.current)
        form.addRow("Selected theme", self.combo)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        row = QHBoxLayout()
        stage = QPushButton("Stage selected theme")
        stage.clicked.connect(self.stage_selection)
        install = QPushButton("Install from folder…")
        install.clicked.connect(self.stage_install)
        remove = QPushButton("Stage removal")
        remove.clicked.connect(self.stage_removal)
        self.preview_button = QPushButton("Preview animation")
        self.preview_button.clicked.connect(self.preview)
        row.addWidget(stage)
        row.addWidget(install)
        row.addWidget(remove)
        row.addWidget(self.preview_button)
        row.addStretch(1)
        self.recover_button = QPushButton("Recover backup")
        self.recover_button.clicked.connect(self.recover)
        self.apply_button = QPushButton("Apply staged change")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.recover_button)
        bottom.addWidget(self.apply_button)
        layout.addWidget(heading)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addLayout(row)
        layout.addWidget(self.status)
        layout.addStretch(1)
        layout.addLayout(bottom)
        self.refresh_recovery()

    def reload_themes(self) -> None:
        selected = self.combo.currentText() if hasattr(self, "combo") else ""
        self.combo.clear()
        themes = list_themes()
        self.combo.addItems(themes)
        if current_theme() in themes:
            self.combo.setCurrentText(current_theme())
        elif selected in themes:
            self.combo.setCurrentText(selected)
        self.combo.setEnabled(bool(themes))

    def _set_staged(self, action: str, payload: object, description: str) -> None:
        self.staged = (action, payload)
        self.status.setText(description)
        self.apply_button.setEnabled(True)

    def stage_selection(self) -> None:
        name = self.combo.currentText()
        if not name:
            return
        if name == current_theme():
            self.status.setText("That theme is already active.")
            return
        self._set_staged("activate", name, f"Staged: activate {name}, then rebuild the initramfs.")

    def stage_install(self) -> None:
        source_text = QFileDialog.getExistingDirectory(self, "Choose a Plymouth theme folder")
        if not source_text:
            return
        source = Path(source_text).resolve()
        if not source.is_dir() or not any(source.glob("*.plymouth")):
            QMessageBox.warning(self, "Invalid theme", "Choose a folder containing a .plymouth theme descriptor.")
            return
        name = source.name
        if not _safe_theme_name(name):
            QMessageBox.warning(self, "Invalid theme name", "The folder name may contain only letters, digits, dot, underscore, and dash.")
            return
        if any((root / name).exists() for root in THEME_ROOTS):
            QMessageBox.warning(self, "Theme already installed", f"A theme named {name} already exists.")
            return
        self._set_staged("install", (source, name), f"Staged: install {source} as {name}, activate it, and rebuild the initramfs.")

    def stage_removal(self) -> None:
        name = self.combo.currentText()
        if not name:
            return
        if name == current_theme():
            QMessageBox.warning(self, "Active theme", "Choose and apply another theme before removing the active one.")
            return
        path = next((root / name for root in THEME_ROOTS if (root / name).is_dir()), None)
        if not path:
            QMessageBox.warning(self, "Theme path not found", "Could not find the selected theme directory.")
            return
        self._set_staged("remove", (path, name), f"Staged: move {name} to the backup area and remove it from the theme list.")

    def preview(self) -> None:
        plymouth = shutil.which("plymouth")
        if plymouth and run([plymouth, "--ping"], timeout=3).returncode == 0:
            self.status.setText("A plymouthd session is already active. LLTweaks will not replace or stop it; previewing another theme needs an isolated preview daemon.")
            return
        tool = shutil.which("plymouth-x11")
        if tool:
            self.status.setText("The X11 preview backend is installed, but launching its plymouthd session needs privilege. Preview is unavailable while escalation is restricted to Apply.")
        else:
            self.status.setText("Animated preview is unavailable: this system has no plymouth-x11 preview command, and starting plymouthd can take over a display. No daemon was started.")

    def apply(self) -> None:
        if not self.staged:
            return
        action, payload = self.staged
        if action == "remove":
            source, name = payload
            backup = backup_name("plymouth", f"{name}.theme")
            script = "\n".join([
                "set -e",
                f"cp -a -- {shlex.quote(str(source))} {shlex.quote(str(backup))}",
                f"rm -rf -- {shlex.quote(str(source))}",
            ])
            result = review_and_run_script(self, "Review Plymouth removal commands", script)
            if result is None:
                return
            if result.returncode:
                self._show_error("Theme removal failed", result)
                return
            self.status.setText(f"Removed {name}. Theme backup: {backup}")
        else:
            if action == "install":
                source, name = payload
                destination = THEME_ROOTS[0] / name
            else:
                name = str(payload)
            backup = backup_name("plymouth", "plymouthd.conf")
            tool = theme_tool()
            if not tool:
                QMessageBox.critical(self, "Plymouth unavailable", "plymouth-set-default-theme was not found.")
                return
            commands = [
                "set -e",
                f"cp --preserve=mode,timestamps {shlex.quote(str(CONFIG))} {shlex.quote(str(backup))}",
            ]
            if action == "install":
                commands.append(f"cp -a -- {shlex.quote(str(source))} {shlex.quote(str(destination))}")
            activate_command = f"{shlex.quote(tool)} {shlex.quote(name)} --rebuild-initrd"
            commands.extend([
                f"if {activate_command}; then",
                "    :",
                "else",
                f"    cp --preserve=mode,timestamps {shlex.quote(str(backup))} {shlex.quote(str(CONFIG))}",
                f"    {shlex.quote(tool)} --rebuild-initrd",
                "    exit 1",
                "fi",
            ])
            result = review_and_run_script(self, "Review Plymouth apply commands", "\n".join(commands), timeout=300)
            if result is None:
                return
            if result.returncode:
                self._show_error("Plymouth apply failed", result)
                return
            self.status.setText(f"Activated {name}; initramfs rebuilt. Backup: {backup}")
        self.staged = None
        self.apply_button.setEnabled(False)
        self.current.setText(current_theme())
        self.reload_themes()
        self.refresh_recovery()

    def recover(self) -> None:
        config_choices = backups("plymouth", "plymouthd.conf")
        theme_dir = BACKUP_ROOT / "plymouth"
        theme_choices = sorted(theme_dir.glob("*.theme.*.bak"), reverse=True) if theme_dir.is_dir() else []
        choices = [*(f"Configuration: {path.name}" for path in config_choices), *(f"Removed theme: {path.name}" for path in theme_choices)]
        if not choices:
            QMessageBox.information(self, "No backup", "No Plymouth configuration backup was found.")
            return
        choice, accepted = QInputDialog.getItem(self, "Recover Plymouth", "Choose a saved item:", choices, 0, False)
        if not accepted:
            return
        if choice.startswith("Removed theme: "):
            backup = theme_dir / choice.removeprefix("Removed theme: ")
            theme_name = backup.name.split(".theme.", 1)[0]
            destination = THEME_ROOTS[0] / theme_name
            if destination.exists():
                QMessageBox.warning(self, "Theme already exists", f"{destination} already exists. Remove or rename it before restoring this backup.")
                return
            script = "\n".join(["set -e", f"cp -a -- {shlex.quote(str(backup))} {shlex.quote(str(destination))}"])
            result = review_and_run_script(self, "Review Plymouth theme recovery commands", script)
            if result is None:
                return
            if result.returncode:
                self._show_error("Theme recovery failed", result)
                return
            self.status.setText(f"Restored theme {theme_name} from {backup}.")
            self.reload_themes()
            self.refresh_recovery()
            return
        backup = next(path for path in config_choices if path.name == choice.removeprefix("Configuration: "))
        tool = theme_tool()
        if not tool:
            QMessageBox.critical(self, "Plymouth unavailable", "plymouth-set-default-theme was not found.")
            return
        current = backup_name("plymouth", "plymouthd.conf")
        restore_commands = [
            f"cp --preserve=mode,timestamps {shlex.quote(str(backup))} {shlex.quote(str(CONFIG))}",
            f"{shlex.quote(tool)} --rebuild-initrd",
        ]
        restore_condition = "if " + " && \\\n    ".join(restore_commands) + "; then"
        script = "\n".join([
            "set -e",
            f"cp --preserve=mode,timestamps {shlex.quote(str(CONFIG))} {shlex.quote(str(current))}",
            restore_condition,
            "    :",
            "else",
            f"    cp --preserve=mode,timestamps {shlex.quote(str(current))} {shlex.quote(str(CONFIG))}",
            f"    {shlex.quote(tool)} --rebuild-initrd",
            "    exit 1",
            "fi",
        ])
        result = review_and_run_script(self, "Review Plymouth recovery commands", script, timeout=300)
        if result is None:
            return
        if result.returncode:
            self._show_error("Plymouth recovery failed", result)
            return
        self.current.setText(current_theme())
        self.status.setText(f"Restored {backup} and rebuilt the initramfs.")
        self.reload_themes()

    def refresh_recovery(self) -> None:
        theme_dir = BACKUP_ROOT / "plymouth"
        self.recover_button.setEnabled(bool(backups("plymouth", "plymouthd.conf")) or (theme_dir.is_dir() and any(theme_dir.glob("*.theme.*.bak"))))

    @staticmethod
    def _show_error(title: str, result: object) -> None:
        QMessageBox.critical(None, title, result.stderr or result.stdout or "The operation failed.")
