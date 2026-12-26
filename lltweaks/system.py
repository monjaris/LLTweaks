"""Small, explicit helpers for staged operations and pkexec commands."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

BACKUP_ROOT = Path("/tmp/lltweaks")


def run(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 1, "", str(exc))


def review_and_run_script(parent, title: str, script: str, timeout: int = 300) -> subprocess.CompletedProcess[str] | None:
    """Show an editable command batch, then run it in one pkexec invocation."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(760, 520)
    layout = QVBoxLayout(dialog)
    note = QLabel("Review or edit these commands. They will run together as administrator after confirmation.")
    note.setWordWrap(True)
    editor = QPlainTextEdit()
    editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    editor.setPlainText(script)
    buttons = QDialogButtonBox()
    buttons.addButton("Confirm and run", QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(note)
    layout.addWidget(editor, 1)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    command_text = editor.toPlainText().strip()
    if not command_text:
        QMessageBox.warning(parent, "No commands", "The command list is empty.")
        return None
    return run(["pkexec", "/usr/bin/bash", "-c", command_text], timeout=timeout)


def make_backup_dir(section: str) -> Path:
    path = BACKUP_ROOT / section
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def backup_name(section: str, filename: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return make_backup_dir(section) / f"{filename}.{stamp}.bak"


def backups(section: str, filename: str) -> list[Path]:
    folder = BACKUP_ROOT / section
    if not folder.is_dir():
        return []
    return sorted(folder.glob(f"{filename}.*.bak"), reverse=True)


