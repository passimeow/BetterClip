# BetterClip

A lightweight, zero-dependency multi-slot plain-text clipboard manager with instant global paste hotkeys. Currently built natively for **Windows**, with a clean OS abstraction layer ready for **macOS**.

## Features

- **5 automatic clipboard slots** (configurable 1–9): every `Ctrl+C` pushes plain text into **Slot 1**, shifting previous items down (`1 → 2 → 3 → 4 → 5`).
- **Programmable plain-text shortcuts**: define custom triggers like `-ex` → `example` (single-line or multi-line) that expand immediately as you type in any app, with word-boundary protection, case-insensitive matching by default, and an optional per-shortcut *Space/Tab/Enter* delimiter toggle.
- **Conflict-free global paste hotkeys**: press **`Ctrl+Alt+Shift+1`** through **`Ctrl+Alt+Shift+5`** from any app to paste that slot directly — without reordering your slots.
- **System tray + toggleable dark popup viewer**: click the tray icon or press **`Ctrl+Alt+Shift+V`** to switch between **Clipboard** slots and **Text Shortcuts**, add/edit/toggle shortcuts, inspect full text, pause capture, or adjust settings.
- **Persistent across restarts**: history, text shortcuts, and settings are stored cleanly in `%APPDATA%\BetterClip\`.
- **Smart deduplication**: copying the same text again promotes it to Slot 1 instead of wasting multiple slots.
- **Brief non-focus-stealing paste toast**: confirms which slot you pasted without pulling focus out of your editor or browser.
- **Optional Start with Windows**: enable from Settings or the tray menu.
- **Zero third-party packages**: runs out of the box on Python 3.10+ using standard library `ctypes` (Win32) and `tkinter`.

## Default Hotkeys

| Action | Default Shortcut (Windows) |
| --- | --- |
| Paste Slot 1 (most recent) | `Ctrl + Alt + Shift + 1` |
| Paste Slot 2 | `Ctrl + Alt + Shift + 2` |
| Paste Slot 3 | `Ctrl + Alt + Shift + 3` |
| Paste Slot 4 | `Ctrl + Alt + Shift + 4` |
| Paste Slot 5 (oldest) | `Ctrl + Alt + Shift + 5` |
| Toggle Popup Viewer | `Ctrl + Alt + Shift + V` |
| Quick-paste while popup is open | `1` – `5` (or click a card) |
| Dismiss popup | `Esc` (or click outside) |

All hotkeys (modifier presets, Numpad `1–5` option, toggle shortcut, and slot count) can be customized live from **Settings**.

## Running BetterClip on Windows

- **Windowless (recommended)**: Double-click **`start_betterclip.bat`** (runs quietly in the Windows system tray with no console window).
- **From terminal (with logs / immediate popup)**:
  ```powershell
  python run_betterclip.py --show
  ```
  *(If `python` points to the Microsoft Store alias, invoke your Python 3 installation directly, e.g. `& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" run_betterclip.py --show`.)*

## Architecture (Windows Now, macOS Next)

```text
betterclip/
├── app.py              # Cross-platform app orchestrator
├── config.py           # JSON config & cross-platform hotkey parser
├── history.py          # Thread-safe N-slot history & atomic JSON persistence
├── icon.py             # Pure-stdlib PNG & Windows ICO generator
├── ui/
│   ├── theme.py        # Dark slate theme & platform fonts
│   └── popup.py        # Popup viewer, Settings dialog, full-text inspector & toast
└── platform/
    ├── base.py         # PlatformBackend abstract interface
    ├── windows.py      # Native Win32 backend (WM_CLIPBOARDUPDATE, RegisterHotKey, SendInput, Shell_NotifyIconW)
    └── macos.py        # Planned macOS Cocoa/Quartz backend stub
```

## Building Installers (Windows & macOS)

### Windows Installer (`BetterClip-1.0.0-Windows-Setup.exe`)
Run:
```powershell
packaging\windows\build_windows.bat
```
This creates a self-contained `dist\BetterClip\BetterClip.exe` via PyInstaller and compiles a full Windows installer (`dist\BetterClip-1.0.0-Windows-Setup.exe`) with Inno Setup 6 (Start Menu shortcut, optional Desktop icon, optional *Start with Windows*, and clean Add/Remove Programs uninstaller).

### macOS Installer (`BetterClip-1.0.0-macOS-<arch>.dmg`)
On a Mac (macOS 12+, Python 3.10+ with Tk):
```bash
chmod +x packaging/macos/build_macos.sh
./packaging/macos/build_macos.sh
```
This builds a native `dist/BetterClip.app` menu-bar bundle and packages a drag-to-Applications `.dmg` installer. On first launch on macOS, grant BetterClip **Accessibility** permission in *System Settings → Privacy & Security → Accessibility* so global hotkeys and text shortcuts work across apps.

### Automated Cross-Platform Builds (GitHub Actions)
Push this repository to GitHub and trigger the **Build Windows & macOS Installers** workflow (or push a tag like `v1.0.0`) to automatically build and download both `BetterClip-Windows-Setup.exe` and `BetterClip-macOS.dmg` without needing a Mac locally.

## Running Tests

```powershell
python -m unittest discover -s tests -v
```
