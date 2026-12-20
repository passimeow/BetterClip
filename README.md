<div align="center">

<img src="docs/betterclip-icon.png" alt="BetterClip icon" width="88" height="88" />

# BetterClip

**A fast, lightweight multi-slot clipboard manager and programmable text expander for Windows & macOS.**

[![Release](https://img.shields.io/badge/release-v1.0.0-6366f1?style=flat-square)](https://github.com/passimeow/BetterClip/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-3b82f6?style=flat-square)](#download--install)
[![Python](https://img.shields.io/badge/python-3.10%2B-10b981?style=flat-square)](#running-from-source)
[![Dependencies](https://img.shields.io/badge/windows%20deps-zero-0f172a?style=flat-square)](#architecture)
[![Privacy](https://img.shields.io/badge/storage-100%25%20local-059669?style=flat-square)](#configuration--data-storage)

[Features](#features) · [Download & Install](#download--install) · [Keyboard Shortcuts](#default-keyboard-shortcuts) · [Text Shortcuts](#programmable-text-shortcuts) · [Configuration](#configuration--data-storage) · [Architecture](#architecture)

</div>

---

**BetterClip** combines two everyday productivity tools into one minimal, distraction-free tray app:

1. **5-Slot Instant Clipboard** — Automatically retains your recent plain-text copies in Slots 1–5 and lets you paste any slot directly from any app with conflict-free global hotkeys, without scrambling your slot order.
2. **Programmable Text Shortcuts** — Define custom triggers like `-ex` → `example` (or full multi-line templates) that expand seamlessly as you type in any application, without clobbering your clipboard.

Everything runs natively and stores data **100% locally** — no cloud sync, no accounts, and no background bloat.

---

## Features

### Multi-Slot Clipboard
- **Automatic 5-slot history (configurable 1–9):** Every standard `Ctrl+C` / `Cmd+C` pushes plain text into **Slot 1** and shifts older entries down (`1 → 2 → 3 → 4 → 5`).
- **Direct-paste global hotkeys:** Press `Ctrl+Alt+Shift+1–5` on Windows (`Cmd+Option+Shift+1–5` on macOS) from any app to paste that slot immediately — chosen specifically to avoid conflicts with browsers, IDEs, and Office apps.
- **Non-destructive pasting:** Pasting Slot 3 keeps all 5 slots in their exact order so you can paste the same slot repeatedly without losing track of positions.
- **Smart deduplication:** Re-copying an existing entry promotes it cleanly to Slot 1 instead of wasting multiple slots on duplicates.
- **Modifier-safe paste injection:** Handles held modifier keys cleanly so global paste combos never trigger stray app menu bars or unintended shortcuts, with optional Slot 1 clipboard restoration.
- **Full-text inspector & quick actions:** Click any card (or press `1–5`) in the popup to paste directly back into your active window, copy without reordering, inspect long/multi-line snippets, or delete individual slots.

### Programmable Text Shortcuts
- **Instant expansion by default:** Typing `-ex` immediately replaces it with `example` the moment you hit the last character — no extra keystroke required.
- **Per-shortcut delimiter option:** Toggle *"Wait for Space, Tab, or Enter"* on individual shortcuts whenever you want prefix-safe triggers (e.g., `-ex` alongside `-ext`).
- **Smart typing awareness:**
  - **Word-boundary protection** by default (`co-ex` will not accidentally expand `-ex`).
  - **Case-insensitive matching** by default (with an optional per-shortcut *Case-sensitive* toggle).
  - **Backspace recovery** — fixing a typo mid-trigger (`-ed` → Backspace → `x`) still expands cleanly.
  - **Automatic context resets** on mouse clicks, app/window switches, arrow keys, and `Ctrl`/`Cmd` shortcuts.
  - **Self-window exclusion** — pauses expansion inside BetterClip's own editor so editing `-ex` never self-expands while you type.
  - **Prefix-collision warnings** — warns you in the editor if an immediate trigger would shadow a longer shortcut.
- **Clipboard-safe hybrid insertion:** Short single-line expansions use native OS Unicode input (`KEYEVENTF_UNICODE` / `CGEventKeyboardSetUnicodeString`) with **zero touch** to your clipboard; long or multi-line templates (like email signatures) paste cleanly and automatically restore your previous clipboard.

### Desktop Polish & Reliability
- **Dark-themed toggleable popup:** Switch cleanly between **Clipboard** and **Text Shortcuts** tabs, pause either feature independently, or open **Settings** to rebind hotkeys live with instant conflict detection.
- **Native system tray & menu bar integration:** Left-click to toggle the popup; right-click for quick-paste slot previews, Text Shortcuts, Pause/Resume controls, Clear History, Settings, and OS login startup.
- **Non-focus-stealing confirmation toasts:** Optional subtle floating notifications confirm slot pastes and text expansions without pulling keyboard focus out of your active app.
- **Persistent & single-instance safe:** History, shortcuts, and settings save atomically to disk across restarts; relaunching BetterClip focuses the running instance instead of spawning duplicates.

---

## Download & Install

Grab the latest standalone installer (no Python installation required) from the [**Releases**](https://github.com/passimeow/BetterClip/releases/latest) page:

| Operating System | Installer | Notes |
| --- | --- | --- |
| **Windows 10 / 11 (x64)** | `BetterClip-1.0.0-Windows-Setup.exe` | Per-user install by default (no admin required), Start Menu shortcut, optional *Start with Windows*, clean Apps & Features uninstaller |
| **macOS 12+ (Apple Silicon)** | `BetterClip-1.0.0-macOS-arm64.dmg` | Drag `BetterClip.app` into `Applications` — native menu bar app |

<details>
<summary><strong>First-run setup notes (Windows SmartScreen & macOS Permissions)</strong></summary>

- **Windows:** Because locally built releases are not EV code-signed, Windows SmartScreen may show a one-time prompt — click **More info → Run anyway**. On Windows 11, the tray icon may start inside the **`^`** (*Show hidden icons*) chevron next to the clock; drag it onto the main taskbar to keep it always visible.
- **macOS:**
  1. On first launch of an unsigned build, right-click **BetterClip.app → Open** (or approve under **System Settings → Privacy & Security → Open Anyway**).
  2. Grant BetterClip **Accessibility** access under **System Settings → Privacy & Security → Accessibility** so global hotkeys and live text shortcuts work across apps.

</details>

### Running from Source

Requires **Python 3.10+**.

**Windows** *(zero external packages required)*:
- Double-click **`start_betterclip.bat`** to launch quietly with no console window, or run from PowerShell:
  ```powershell
  python run_betterclip.py --show
  ```

**macOS**:
```bash
python3 -m pip install ".[macos]"
python3 run_betterclip.py --show
```

---

## Default Keyboard Shortcuts

| Action | Windows | macOS |
| --- | --- | --- |
| Paste **Slot 1** *(most recent)* | `Ctrl + Alt + Shift + 1` | `Cmd + Option + Shift + 1` |
| Paste **Slot 2** | `Ctrl + Alt + Shift + 2` | `Cmd + Option + Shift + 2` |
| Paste **Slot 3** | `Ctrl + Alt + Shift + 3` | `Cmd + Option + Shift + 3` |
| Paste **Slot 4** | `Ctrl + Alt + Shift + 4` | `Cmd + Option + Shift + 4` |
| Paste **Slot 5** *(oldest)* | `Ctrl + Alt + Shift + 5` | `Cmd + Option + Shift + 5` |
| Toggle Popup Viewer | `Ctrl + Alt + Shift + V` | `Cmd + Option + Shift + V` |
| Quick-paste *(while Clipboard tab is open)* | `1` – `5` or click card | `1` – `5` or click card |
| Dismiss Popup | `Esc` or click outside | `Esc` or click outside |

> All modifier combinations (including presets like `Ctrl+Alt`, `Alt+Shift`, `Ctrl+Shift`, optional **Numpad `1–9`**, custom toggle hotkey, and slot count `1–9`) can be customized live in **Settings**.

---

## Programmable Text Shortcuts

Open BetterClip → **Text Shortcuts** → **`+ New`** to create shortcuts:

| Trigger | Expands To | Mode | Result |
| --- | --- | --- | --- |
| `-ex` | `example` | Immediate *(default)* | Typing `-ex` immediately becomes `example` |
| `-em` | `name@example.com` | Immediate *(default)* | Typing `-em` immediately inserts your email |
| `-sig` | `Best regards,\nYour Name` | Space / Tab / Enter | Typing `-sig` + `Space` inserts the multi-line signature |

Each shortcut can be individually enabled/disabled, edited, or deleted without restarting BetterClip.

---

## Configuration & Data Storage

All user data is stored locally as human-readable JSON with atomic writes:

| Platform | Data Directory |
| --- | --- |
| **Windows** | `%APPDATA%\BetterClip\` |
| **macOS** | `~/Library/Application Support/BetterClip/` |

Files stored in the data directory:
- `config.json` — Hotkey bindings, slot count, deduplication, toast, and startup preferences
- `history.json` — Persisted plain-text clipboard slots
- `snippets.json` — Programmable text shortcuts
- `betterclip.log` — Rotating diagnostic log (512 KB cap)

---

## Architecture

BetterClip isolates all OS-specific integrations behind a single `PlatformBackend` interface while sharing the core history, snippet expansion state machine, configuration, icon generator, and Tkinter UI across platforms:

```text
betterclip/
├── app.py                  # Cross-platform application orchestrator
├── config.py               # JSON config & cross-platform hotkey parser
├── history.py              # Thread-safe N-slot history & atomic persistence
├── snippets.py             # Programmable text shortcut store & rolling matcher
├── icon.py                 # Pure-stdlib PNG, Windows .ico, & macOS .icns generator
├── ui/
│   ├── theme.py            # Dark slate palette & platform typography
│   └── popup.py            # Tabbed popup viewer, shortcut editor, inspector, settings & toast
└── platform/
    ├── base.py             # Abstract PlatformBackend contract
    ├── windows.py          # Native Win32 backend (WM_CLIPBOARDUPDATE, RegisterHotKey, WH_KEYBOARD_LL, SendInput, Shell_NotifyIconW)
    └── macos.py            # Native macOS backend (NSPasteboard, CGEventTap, CGEventPost, NSStatusBar, LaunchAgent)
packaging/
├── generate_assets.py      # Generates .ico, .icns, and 256px PNG build assets
├── windows/                # PyInstaller spec, Inno Setup 6 script, and build_windows.bat
└── macos/                  # PyInstaller .app spec and build_macos.sh (.dmg builder)
```

---

## Development & Building Installers

### Run the Test Suite
```powershell
python -m unittest discover -s tests -v
```

### Build Installers Locally
- **Windows (`dist\BetterClip-1.0.0-Windows-Setup.exe`):**
  ```powershell
  packaging\windows\build_windows.bat
  ```
- **macOS (`dist/BetterClip-1.0.0-macOS-<arch>.dmg`):**
  ```bash
  chmod +x packaging/macos/build_macos.sh
  ./packaging/macos/build_macos.sh
  ```

### Automated Releases (GitHub Actions)
Pushing a version tag (e.g. `v1.1.0`) or running the workflow manually triggers [`.github/workflows/build-installers.yml`](.github/workflows/build-installers.yml), which runs unit tests on both `windows-latest` and `macos-latest`, compiles both installers, and publishes them directly to a GitHub Release.
