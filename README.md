# LLTweaks

LLTweaks(Low-Level Tweaks) is a PySide6 desktop app for staged Linux boot configuration changes.
System writes happen only after **Apply**. Before `pkexec` runs, LLTweaks opens one review window containing the full command batch; you can edit the commands or cancel.
LLTweaks is licensed under GPL-3.0-or-later. See [LICENSE](LICENSE).

## Small note
This is my first github project to be vibe-coded.
The code is reviewed by me and approved to be safe.
App stores backup files in /tmp/lltweaks, just in case anything occurs.
The safety oriented code will be reviewed as it gets updated.

## Run from this checkout

```sh
git clone https://github.com/monjaris/LLTweaks
cd LLTweaks
uv run lltweaks
```

The app currently provides:

- **EFI:** reorder entries, stage removal of entries that can be reconstructed, add a loader entry, and recover a saved EFI snapshot.
- **GRUB:** reorder top-level `menuentry` and `submenu` blocks in the existing `grub.cfg`; the staged result must pass `grub-script-check` before it can be applied.
- **Plymouth:** list themes, stage activation, install a theme folder, stage removal, rebuild the initramfs, and recover configuration or removed theme backups.

Again, backups are kept under `/tmp/lltweaks/`. Since `/tmp` is normally cleared at reboot, copy backups elsewhere if you need them to survive a restart.

## Preview and system support

Plymouth animation preview needs a preview-capable Plymouth X11 backend and a safe way to host its daemon. LLTweaks does not start `plymouthd` in the desktop session because it can take over the display. If the required backend is unavailable, the preview control explains why.

GRUB changes target an existing `/boot/grub/grub.cfg` or `/boot/grub2/grub.cfg` directly. EFI changes require a UEFI boot and `efibootmgr`. Plymouth changes require `plymouth-set-default-theme` and its initramfs rebuild support.
