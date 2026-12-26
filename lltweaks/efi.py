from __future__ import annotations

import json
import re
import shlex
import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lltweaks.system import backup_name, backups, review_and_run_script, run


def read_efibootmgr() -> tuple[str, list[dict[str, str]], list[str]]:
    tool = shutil.which("efibootmgr")
    if not tool:
        return "efibootmgr is not installed.", [], []
    result = run([tool, "-v"])
    if result.returncode:
        return result.stderr or result.stdout or "Could not read EFI variables.", [], []
    order_match = re.search(r"^BootOrder:\s*(.*)$", result.stdout, re.M)
    order = [part.strip().upper() for part in (order_match.group(1).split(",") if order_match else []) if part.strip()]
    entries: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        match = re.match(r"^Boot([0-9A-Fa-f]{4})(\*)?\s+(.*)$", line)
        if not match:
            continue
        number, active, rest = match.groups()
        label = re.split(
            r"\s+(?:HD\(|File\(|VenHw\(|FvFile\(|BBS\()",
            rest,
            1,
        )[0].strip()
        item = {
            "id": number.upper(),
            "active": "yes" if active else "no",
            "label": label,
            "raw": line,
        }
        hd = re.search(r"HD\((\d+),GPT,([0-9A-Fa-f-]+)", line, re.I)
        loader = re.search(r"/\\(EFI\\[^\s]*?\.efi)", line, re.I)
        if hd and loader:
            item["part"] = hd.group(1)
            item["partuuid"] = hd.group(2).lower()
            item["loader"] = "\\" + loader.group(1).replace("/", "")
            item["disk"] = _disk_for_partuuid(item["partuuid"]) or ""
        entries.append(item)
    return "", entries, order


def _disk_for_partuuid(partuuid: str) -> str | None:
    result = run(["/usr/bin/lsblk", "-rpn", "-o", "NAME,PARTUUID,TYPE"])
    if result.returncode:
        return None
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[1].lower() != partuuid or fields[2] != "part":
            continue
        partition = fields[0]
        parent = re.sub(r"p\d+$", "", partition)
        if parent == partition:
            parent = re.sub(r"\d+$", "", partition)
        if parent != partition:
            return parent
    return None


def backup_snapshot() -> tuple[Path | None, str]:
    error, entries, order = read_efibootmgr()
    if error:
        return None, error
    path = backup_name("efi", "efibootmgr").with_suffix(".json")
    path.write_text(json.dumps({"entries": entries, "order": order}, indent=2), encoding="utf-8")
    return path, ""


class EfiPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.entries: list[dict[str, str]] = []
        self.order: list[str] = []
        self.deleted_ids: set[str] = set()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 32, 36, 28)
        heading = QLabel("EFI boot entries")
        self.info = QLabel("Firmware changes are staged. Applying or restoring entries uses pkexec.")
        self.info.setWordWrap(True)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Boot number", "Entry"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        controls = QHBoxLayout()
        up = QPushButton("Move up")
        down = QPushButton("Move down")
        up.clicked.connect(lambda: self.move(-1))
        down.clicked.connect(lambda: self.move(1))
        self.remove_button = QPushButton("Stage removal")
        self.remove_button.clicked.connect(self.stage_remove)
        self.apply_button = QPushButton("Apply EFI changes")
        self.apply_button.clicked.connect(self.apply)
        controls.addWidget(up)
        controls.addWidget(down)
        controls.addWidget(self.remove_button)
        controls.addStretch(1)
        self.recover_button = QPushButton("Recover saved order")
        self.recover_button.clicked.connect(self.recover)
        controls.addWidget(self.recover_button)
        controls.addWidget(self.apply_button)

        add_label = QLabel("Add an EFI entry")
        form = QFormLayout()
        self.label = QLineEdit()
        self.label.setPlaceholderText("Linux bootloader")
        self.disk = QLineEdit()
        self.disk.setPlaceholderText("/dev/nvme0n1")
        self.part = QSpinBox()
        self.part.setRange(1, 999)
        self.loader = QLineEdit()
        self.loader.setPlaceholderText(r"\EFI\Linux\grubx64.efi")
        form.addRow("Label", self.label)
        form.addRow("Disk", self.disk)
        form.addRow("EFI partition number", self.part)
        form.addRow("EFI loader path", self.loader)
        self.add_button = QPushButton("Stage new entry")
        self.add_button.clicked.connect(self.stage_add)
        layout.addWidget(heading)
        layout.addWidget(self.info)
        layout.addWidget(self.table, 1)
        layout.addLayout(controls)
        layout.addWidget(add_label)
        layout.addLayout(form)
        layout.addWidget(self.add_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.load()

    def load(self) -> None:
        error, self.entries, self.order = read_efibootmgr()
        self.table.setRowCount(0)
        if error:
            self.info.setText(error)
            for widget in (self.table, self.apply_button, self.remove_button, self.add_button):
                widget.setEnabled(False)
            return
        by_id = {entry["id"]: entry for entry in self.entries}
        ordered = [by_id[number] for number in self.order if number in by_id]
        ordered.extend(entry for entry in self.entries if entry["id"] not in self.order)
        self.entries = ordered
        for row, entry in enumerate(self.entries):
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(entry["id"]))
            self.table.setItem(row, 1, QTableWidgetItem(entry["label"]))
        self.info.setText(f"{len(self.entries)} firmware entries · order {', '.join(self.order) or 'not set'}")
        folder = Path("/tmp/lltweaks/efi")
        self.recover_button.setEnabled(folder.is_dir() and any(folder.glob("efibootmgr.*.json")))

    def move(self, delta: int) -> None:
        row = self.table.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.table.rowCount():
            return
        items = [self.table.takeItem(row, col) for col in range(2)]
        self.table.removeRow(row)
        self.table.insertRow(target)
        for col, item in enumerate(items):
            self.table.setItem(target, col, item)
        self.table.selectRow(target)

    def stage_remove(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        number = self.table.item(row, 0).text()
        entry = next((entry for entry in self.entries if entry["id"] == number), None)
        if not entry:
            return
        if not all(entry.get(key) for key in ("disk", "part", "loader")):
            QMessageBox.warning(
                self,
                "Entry cannot be safely recovered",
                "This firmware entry does not expose a standard GPT loader path. It can be reordered, but the app cannot promise to recreate it after deletion.",
            )
            return
        self.entries.remove(entry)
        self.deleted_ids.add(number)
        self.table.removeRow(row)
        self.info.setText(f"Staged removal of Boot{number}. A snapshot will be saved before applying.")

    def stage_add(self) -> None:
        label = self.label.text().strip()
        disk = self.disk.text().strip()
        loader = self.loader.text().strip()
        valid_loader = re.fullmatch(r"\\EFI\\[^\r\n]+", loader, re.I)
        if not label or not disk.startswith("/dev/") or not Path(disk).exists() or not valid_loader:
            QMessageBox.warning(
                self,
                "Invalid EFI entry",
                "Enter a label, an existing /dev disk, and a loader path beginning with \\EFI\\.",
            )
            return
        self.info.setText(f"Staged new entry: {label} ({disk}, partition {self.part.value()}, {loader})")
        self._pending_add = (label, disk, self.part.value(), loader)

    def apply(self) -> None:
        order = [self.table.item(row, 0).text() for row in range(self.table.rowCount())]
        # efibootmgr assigns a number when the new entry is created.
        if not getattr(self, "_pending_add", None) and order == self.order and len(order) == len(self.entries):
            return
        snapshot, error = backup_snapshot()
        if error or not snapshot:
            QMessageBox.critical(self, "EFI backup failed", error or "Could not save a snapshot.")
            return
        pending = getattr(self, "_pending_add", None)
        desired = [self.table.item(row, 0).text() for row in range(self.table.rowCount())]
        tool = shutil.which("efibootmgr") or "/usr/bin/efibootmgr"
        lines = ["set -e", f"tool={shlex.quote(tool)}"]
        if pending:
            lines.append(
                'before_ids="$($tool | sed -n '
                "'s/^Boot\\([0-9A-Fa-f]\\{4\\}\\).*/\\1/p' "
                '| paste -sd, -)"'
            )
        for number in sorted(self.deleted_ids):
            lines.append(f"$tool --bootnum {shlex.quote(number)} --delete-bootnum")
        if pending:
            label, disk, part, loader = pending
            create_command = (
                f"$tool --create --disk {shlex.quote(disk)} "
                f"--part {part} --label {shlex.quote(label)} "
                f"--loader {shlex.quote(loader)}"
            )
            lines.append(create_command)
            lines.extend([
                'after_ids="$($tool | sed -n '
                "'s/^Boot\\([0-9A-Fa-f]\\{4\\}\\).*/\\1/p' "
                '| paste -sd, -)"',
                'new_id=""',
                'IFS=, read -r -a boot_ids <<< "$after_ids"',
                'for id in "${boot_ids[@]}"; do',
                '    case ",$before_ids," in',
                '        *",$id,"*)',
                '            ;;',
                '        *)',
                '            new_id="$id"',
                '            break',
                '            ;;',
                '    esac',
                'done',
                '[ -n "$new_id" ]',
            ])
            desired_csv = ",".join(desired)
            lines.append(f"desired_order={shlex.quote(desired_csv)}")
            lines.append('desired_order="${desired_order:+$desired_order,}$new_id"')
            lines.append('$tool --bootorder "$desired_order"')
        elif desired:
            lines.append(
                f"$tool --bootorder {shlex.quote(','.join(desired))}"
            )
        result = review_and_run_script(self, "Review EFI commands", "\n".join(lines), timeout=120)
        if result is None:
            return
        if result.returncode:
            QMessageBox.critical(self, "EFI apply failed", result.stderr or result.stdout or "The command batch failed.")
            return
        self._pending_add = None
        self.deleted_ids.clear()
        self.load()
        QMessageBox.information(self, "EFI updated", f"Firmware changes applied. Snapshot: {snapshot}")

    def recover(self) -> None:
        folder = Path("/tmp/lltweaks/efi")
        jsons = sorted(folder.glob("efibootmgr.*.json"), reverse=True) if folder.is_dir() else []
        snapshot = jsons[0] if jsons else None
        if not snapshot:
            QMessageBox.information(self, "No EFI snapshot", "No EFI snapshot is available.")
            return
        try:
            data = json.loads(snapshot.read_text(encoding="utf-8"))
            order = [str(value) for value in data["order"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.critical(self, "Invalid EFI snapshot", str(exc))
            return
        error, current, _ = read_efibootmgr()
        if error:
            QMessageBox.critical(self, "EFI recovery failed", error)
            return
        saved_by_id = {entry["id"]: entry for entry in data.get("entries", [])}
        current_ids = {entry["id"] for entry in current}
        tool = shutil.which("efibootmgr") or "/usr/bin/efibootmgr"
        lines = ["set -e", f"tool={shlex.quote(tool)}"]
        for extra in current:
            if extra["id"] not in saved_by_id:
                lines.append(f"$tool --bootnum {shlex.quote(extra['id'])} --delete-bootnum")
        for number, entry in saved_by_id.items():
            if number in current_ids:
                continue
            if not all(entry.get(key) for key in ("disk", "part", "loader")):
                QMessageBox.critical(
                    self,
                    "EFI recovery incomplete",
                    f"Boot{number} has no supported GPT disk mapping in its snapshot; it cannot be recreated safely.",
                )
                return
            create_command = (
                f"$tool --create-only --bootnum {shlex.quote(number)} "
                f"--disk {shlex.quote(entry['disk'])} "
                f"--part {shlex.quote(entry['part'])} "
                f"--label {shlex.quote(entry['label'])} "
                f"--loader {shlex.quote(entry['loader'])}"
            )
            lines.append(create_command)
            flag = "--active" if entry.get("active") == "yes" else "--inactive"
            lines.append(f"$tool --bootnum {shlex.quote(number)} {flag}")
        if not order:
            QMessageBox.warning(self, "EFI recovery incomplete", "The saved BootOrder is empty; no changes were run.")
            return
        lines.append(f"$tool --bootorder {shlex.quote(','.join(order))}")
        result = review_and_run_script(self, "Review EFI recovery commands", "\n".join(lines), timeout=120)
        if result is None:
            return
        if result.returncode:
            QMessageBox.critical(self, "EFI recovery failed", result.stderr or result.stdout or "The command batch failed.")
            return
        self.load()
        QMessageBox.information(self, "EFI order recovered", f"Restored order from {snapshot.name}.")
