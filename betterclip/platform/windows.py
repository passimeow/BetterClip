"""Native Win32 platform backend for BetterClip (zero third-party dependencies).

Uses ctypes against user32, kernel32, shell32, and shcore:
- Event-driven clipboard monitoring via AddClipboardFormatListener (WM_CLIPBOARDUPDATE)
- OS-level global hotkeys via RegisterHotKey (no keyboard hook / no AV false positives)
- Clean modifier-safe Ctrl+V paste simulation via SendInput
- Native Windows system tray icon & context menu via Shell_NotifyIconW + TrackPopupMenu
- Single-instance mutex & relaunch activation via registered broadcast message
- Startup integration via HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import queue
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .. import APP_NAME
from ..config import HotkeySpec, get_data_dir
from ..history import ClipboardEntry
from ..icon import ensure_icon_files
from ..snippets import ExpansionMatch, SnippetExpander, TextSnippet
from .base import HotkeyRegistrationResult, PlatformBackend, TrayAction

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Win32 constants
# ---------------------------------------------------------------------------
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_CLIPBOARDUPDATE = 0x031D
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_APP_CMD = WM_APP + 2

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

MF_STRING = 0x00000000
MF_GRAYED = 0x00000001
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
LLKHF_LOWER_IL_INJECTED = 0x00000002
LLKHF_INJECTED = 0x00000010

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_INSERT = 0x2D
VK_DELETE = 0x2E
VK_NUMLOCK = 0x90
VK_SCROLL = 0x91
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_V = 0x56

MODIFIER_VKS = frozenset({
    VK_SHIFT, VK_LSHIFT, VK_RSHIFT,
    VK_CONTROL, VK_LCONTROL, VK_RCONTROL,
    VK_MENU, VK_LMENU, VK_RMENU,
    VK_LWIN, VK_RWIN,
    VK_CAPITAL, VK_NUMLOCK, VK_SCROLL,
})

RESET_BUFFER_VKS = frozenset({
    VK_LEFT, VK_RIGHT, VK_UP, VK_DOWN,
    VK_HOME, VK_END, VK_PRIOR, VK_NEXT,
    VK_ESCAPE, VK_DELETE, VK_INSERT,
})

DELIMITER_VKS = {
    VK_SPACE: " ",
    VK_TAB: "\t",
    VK_RETURN: "\n",
}

MAPVK_VK_TO_VSC = 0
SPI_GETWORKAREA = 0x0030
HWND_BROADCAST = 0xFFFF
ERROR_ALREADY_EXISTS = 183

GW_HWNDNEXT = 2
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

# Tray menu command IDs
MENU_ID_TOGGLE_POPUP = 1001
MENU_ID_TOGGLE_PAUSE = 1002
MENU_ID_CLEAR_HISTORY = 1003
MENU_ID_SETTINGS = 1004
MENU_ID_TOGGLE_STARTUP = 1005
MENU_ID_QUIT = 1006
MENU_ID_OPEN_SHORTCUTS = 1007
MENU_ID_TOGGLE_SNIPPETS_PAUSE = 1008
MENU_ID_SLOT_BASE = 2000  # 2001..2009 -> Slot 1..9

IGNORED_WINDOW_CLASSES = {
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland",
    "Progman",
    "WorkerW",
    "Windows.UI.Core.CoreWindow",
    "BetterClipMessageWindow",
}

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
SINGLE_INSTANCE_MUTEX = "Local\\BetterClip_SingleInstance_Mutex_v1"
ACTIVATE_BROADCAST_MSG = "BetterClip_ActivateExisting_v1"

# ---------------------------------------------------------------------------
# Key / Modifier mappings (pure data, testable on any OS)
# ---------------------------------------------------------------------------
MODIFIER_TO_WIN32: Dict[str, int] = {
    "ctrl": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "meta": MOD_WIN,
}

NAMED_KEY_TO_VK: Dict[str, int] = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "escape": 0x1B,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "grave": 0xC0,
}


def hotkey_spec_to_win32(spec: HotkeySpec) -> Tuple[int, int]:
    """Convert a normalized HotkeySpec into Win32 (fsModifiers, vk)."""
    fs_mods = MOD_NOREPEAT
    for mod in spec.modifiers:
        if mod not in MODIFIER_TO_WIN32:
            raise ValueError(f"Unsupported Windows modifier: {mod!r}")
        fs_mods |= MODIFIER_TO_WIN32[mod]

    key = spec.key.lower()
    if len(key) == 1 and ("0" <= key <= "9" or "a" <= key <= "z"):
        vk = ord(key.upper())
    elif key.startswith("numpad") and len(key) == 7 and key[6].isdigit():
        vk = 0x60 + int(key[6])
    elif key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + (int(key[1:]) - 1)
    elif key in NAMED_KEY_TO_VK:
        vk = NAMED_KEY_TO_VK[key]
    else:
        raise ValueError(f"Unsupported Windows virtual key: {key!r}")

    return fs_mods, vk


# ---------------------------------------------------------------------------
# 64-bit safe ctypes structures & Win32 prototypes
# ---------------------------------------------------------------------------
LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

_WIN_CALLBACK = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = _WIN_CALLBACK(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)
HOOKPROC = _WIN_CALLBACK(LRESULT, ctypes.c_int, WPARAM, LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


class _Win32API:
    """Lazily bound, strictly typed Win32 API bindings."""

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        u = self.user32
        k = self.kernel32
        s = self.shell32

        # Kernel32
        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalUnlock.restype = wintypes.BOOL
        k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL

        # User32: Windowing & messages
        u.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        u.RegisterClassExW.restype = wintypes.ATOM
        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u.UnregisterClassW.restype = wintypes.BOOL
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = LRESULT
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT

        # User32: Clipboard
        u.AddClipboardFormatListener.argtypes = [wintypes.HWND]
        u.AddClipboardFormatListener.restype = wintypes.BOOL
        u.RemoveClipboardFormatListener.argtypes = [wintypes.HWND]
        u.RemoveClipboardFormatListener.restype = wintypes.BOOL
        u.GetClipboardSequenceNumber.argtypes = []
        u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.IsClipboardFormatAvailable.restype = wintypes.BOOL
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.CloseClipboard.argtypes = []
        u.CloseClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.argtypes = []
        u.EmptyClipboard.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE

        # User32: Hotkeys & input
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        u.RegisterHotKey.restype = wintypes.BOOL
        u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u.UnregisterHotKey.restype = wintypes.BOOL
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.GetKeyState.argtypes = [ctypes.c_int]
        u.GetKeyState.restype = ctypes.c_short
        u.GetKeyboardLayout.argtypes = [wintypes.DWORD]
        u.GetKeyboardLayout.restype = ctypes.c_void_p
        u.ToUnicodeEx.argtypes = [
            wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ubyte),
            wintypes.LPWSTR, ctypes.c_int, wintypes.UINT, ctypes.c_void_p,
        ]
        u.ToUnicodeEx.restype = ctypes.c_int
        u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        u.MapVirtualKeyW.restype = wintypes.UINT
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        u.SetWindowsHookExW.restype = wintypes.HANDLE
        u.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        u.UnhookWindowsHookEx.restype = wintypes.BOOL
        u.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, WPARAM, LPARAM]
        u.CallNextHookEx.restype = LRESULT

        # User32: Tray menu, icons, focus & screen geometry
        u.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.LoadImageW.restype = wintypes.HANDLE
        u.DestroyIcon.argtypes = [wintypes.HICON]
        u.DestroyIcon.restype = wintypes.BOOL
        u.CreatePopupMenu.argtypes = []
        u.CreatePopupMenu.restype = wintypes.HMENU
        u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL
        u.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
        u.SetMenuDefaultItem.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        u.TrackPopupMenu.restype = wintypes.BOOL
        u.DestroyMenu.argtypes = [wintypes.HMENU]
        u.DestroyMenu.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.GetForegroundWindow.argtypes = []
        u.GetForegroundWindow.restype = wintypes.HWND
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsIconic.argtypes = [wintypes.HWND]
        u.IsIconic.restype = wintypes.BOOL
        u.GetTopWindow.argtypes = [wintypes.HWND]
        u.GetTopWindow.restype = wintypes.HWND
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetWindow.restype = wintypes.HWND
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        u.SystemParametersInfoW.restype = wintypes.BOOL
        u.GetParent.argtypes = [wintypes.HWND]
        u.GetParent.restype = wintypes.HWND
        u.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.SetWindowPos.restype = wintypes.BOOL

        if ctypes.sizeof(ctypes.c_void_p) == 8:
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        else:
            u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongW.restype = wintypes.LONG
            u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
            u.SetWindowLongW.restype = wintypes.LONG

        # Shell32
        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        s.Shell_NotifyIconW.restype = wintypes.BOOL


def _key_is_down(api: _Win32API, vk: int) -> bool:
    return bool(api.user32.GetAsyncKeyState(vk) & 0x8000)


def _make_key_input(api: _Win32API, vk: int, key_up: bool = False) -> INPUT:
    scan = api.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in (VK_RCONTROL, VK_RMENU, VK_LWIN, VK_RWIN):
        flags |= KEYEVENTF_EXTENDEDKEY
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


class WindowsBackend(PlatformBackend):
    """Native Windows implementation of PlatformBackend."""

    def __init__(
        self,
        on_clipboard_text: Callable[[str], None],
        on_hotkey: Callable[[str], None],
        on_tray_action: Callable[[TrayAction], None],
        on_activate_existing: Optional[Callable[[], None]] = None,
        on_snippet_expanded: Optional[Callable[[ExpansionMatch], None]] = None,
    ) -> None:
        super().__init__(
            on_clipboard_text=on_clipboard_text,
            on_hotkey=on_hotkey,
            on_tray_action=on_tray_action,
            on_activate_existing=on_activate_existing,
            on_snippet_expanded=on_snippet_expanded,
        )
        self._api = _Win32API()
        self._mutex_handle: Optional[int] = None
        self._activate_msg_id: int = self._api.user32.RegisterWindowMessageW(ACTIVATE_BROADCAST_MSG)
        self._taskbar_created_msg_id: int = self._api.user32.RegisterWindowMessageW("TaskbarCreated")

        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._ready_event = threading.Event()
        self._start_error: Optional[BaseException] = None
        self._start_hotkey_result: Optional[HotkeyRegistrationResult] = None

        self._cmd_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._wndproc_ref: Optional[WNDPROC] = None
        self._class_name = "BetterClipMessageWindow"
        self._hinstance = self._api.kernel32.GetModuleHandleW(None)

        # Hotkey bookkeeping (owned by message-loop thread)
        self._hotkey_id_to_action: Dict[int, str] = {}
        self._next_hotkey_id = 1

        # Self-change clipboard suppression
        self._suppress_lock = threading.Lock()
        self._suppressed_seq: Optional[int] = None
        self._suppressed_text: Optional[str] = None
        self._suppress_until: float = 0.0

        # Serialized paste execution + optional clipboard restoration
        self._paste_lock = threading.Lock()
        self._restore_timer: Optional[threading.Timer] = None
        self._restore_gen = 0

        # Tray state (protected by _tray_lock)
        self._tray_lock = threading.Lock()
        self._tray_entries: List[ClipboardEntry] = []
        self._tray_slot_labels: Dict[int, str] = {}
        self._tray_toggle_label: str = "Ctrl+Alt+Shift+V"
        self._tray_paused: bool = False
        self._tray_start_with_os: bool = False
        self._tray_snippets_count: int = 0
        self._tray_snippets_paused: bool = False
        self._tray_added: bool = False
        self._hicon_active: Optional[int] = None
        self._hicon_paused: Optional[int] = None
        self._active_ico_path: Optional[Path] = None
        self._paused_ico_path: Optional[Path] = None

        # Text expansion engine & low-level Win32 input hooks
        self._expander = SnippetExpander()
        self._kbd_hook_handle: Optional[int] = None
        self._mouse_hook_handle: Optional[int] = None
        self._kbd_hook_proc: Optional[HOOKPROC] = None
        self._mouse_hook_proc: Optional[HOOKPROC] = None
        self._last_hook_hwnd: Optional[int] = None

    # ------------------------------------------------------------------
    # Single instance & DPI
    # ------------------------------------------------------------------
    def acquire_single_instance(self) -> bool:
        ctypes.set_last_error(0)
        handle = self._api.kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
        err = ctypes.get_last_error()
        if not handle:
            logger.warning("CreateMutexW failed with error %d; continuing anyway.", err)
            return True
        if err == ERROR_ALREADY_EXISTS:
            self._api.kernel32.CloseHandle(handle)
            if self._activate_msg_id:
                self._api.user32.PostMessageW(HWND_BROADCAST, self._activate_msg_id, 0, 0)
            return False
        self._mutex_handle = handle
        return True

    def enable_dpi_awareness(self) -> None:
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            shcore.SetProcessDpiAwareness.restype = ctypes.c_long
            # PROCESS_SYSTEM_DPI_AWARE = 1 (crisp on Tk 8.6 without multi-monitor scale drift)
            shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                self._api.user32.SetProcessDPIAware()
            except Exception:
                pass

    def configure_noactivate_overlay(self, window_id: int) -> None:
        """Apply WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT to a Tk Toplevel."""
        try:
            # Tk's winfo_id() may return the inner frame; walk to top-level wrapper if parented
            hwnd = int(window_id)
            parent = self._api.user32.GetParent(hwnd)
            if parent:
                hwnd = parent
            if ctypes.sizeof(ctypes.c_void_p) == 8:
                ex_style = self._api.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
                new_style = ex_style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_TOPMOST
                self._api.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_style)
            else:
                ex_style = self._api.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                new_style = ex_style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_TOPMOST
                self._api.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            self._api.user32.SetWindowPos(
                hwnd,
                0,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
        except Exception as exc:
            logger.debug("Could not apply WS_EX_NOACTIVATE: %s", exc)

    # ------------------------------------------------------------------
    # Lifecycle & message loop thread
    # ------------------------------------------------------------------
    def start(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        if self._thread is not None and self._thread.is_alive():
            return self.update_hotkeys(bindings)

        self._active_ico_path, self._paused_ico_path, _ = ensure_icon_files(get_data_dir() / "icons")
        self._ready_event.clear()
        self._start_error = None
        self._start_hotkey_result = None

        self._thread = threading.Thread(
            target=self._run_message_loop,
            args=(dict(bindings),),
            name="BetterClipWin32Loop",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=10.0)

        if self._start_error is not None:
            raise self._start_error
        if self._start_hotkey_result is None:
            raise RuntimeError("Windows backend failed to initialize within timeout.")
        return self._start_hotkey_result

    def stop(self) -> None:
        with self._paste_lock:
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

        hwnd = self._hwnd
        if hwnd:
            self._post_to_loop(self._shutdown_on_loop)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
        self._hwnd = None

        if self._mutex_handle:
            self._api.kernel32.CloseHandle(self._mutex_handle)
            self._mutex_handle = None

    def _post_to_loop(self, fn: Callable[[], None]) -> None:
        self._cmd_queue.put(fn)
        hwnd = self._hwnd
        if hwnd:
            self._api.user32.PostMessageW(hwnd, WM_APP_CMD, 0, 0)

    def _run_message_loop(self, initial_bindings: Dict[str, HotkeySpec]) -> None:
        try:
            self._wndproc_ref = WNDPROC(self._wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = self._hinstance
            wc.lpszClassName = self._class_name

            atom = self._api.user32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                err = ctypes.get_last_error()
                # ERROR_CLASS_ALREADY_EXISTS = 1410 is harmless on restart in same process
                if err != 1410:
                    raise OSError(err, "RegisterClassExW failed")

            hwnd = self._api.user32.CreateWindowExW(
                0,
                self._class_name,
                f"{APP_NAME} Hidden Window",
                0,
                0,
                0,
                0,
                0,
                None,
                None,
                self._hinstance,
                None,
            )
            if not hwnd:
                raise OSError(ctypes.get_last_error(), "CreateWindowExW failed")

            self._hwnd = hwnd

            if not self._api.user32.AddClipboardFormatListener(hwnd):
                logger.warning("AddClipboardFormatListener failed (err=%d)", ctypes.get_last_error())

            self._load_tray_icons()
            self._add_or_update_tray_icon(add=True)
            self._start_hotkey_result = self._apply_hotkeys_on_loop(initial_bindings)
            self._install_input_hooks_on_loop()
        except BaseException as exc:
            self._start_error = exc
            self._ready_event.set()
            return

        self._ready_event.set()

        msg = wintypes.MSG()
        while self._api.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._api.user32.TranslateMessage(ctypes.byref(msg))
            self._api.user32.DispatchMessageW(ctypes.byref(msg))

        # Cleanup after WM_QUIT
        self._cleanup_resources_on_loop()

    def _shutdown_on_loop(self) -> None:
        hwnd = self._hwnd
        if hwnd:
            self._api.user32.DestroyWindow(hwnd)

    def _cleanup_resources_on_loop(self) -> None:
        self._destroy_tray_icons()
        try:
            self._api.user32.UnregisterClassW(self._class_name, self._hinstance)
        except Exception:
            pass

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_APP_CMD:
                while True:
                    try:
                        fn = self._cmd_queue.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        fn()
                    except Exception:
                        logger.exception("Error executing command on Win32 loop")
                return 0

            if msg == WM_CLIPBOARDUPDATE:
                self._handle_clipboard_update()
                return 0

            if msg == WM_HOTKEY:
                action = self._hotkey_id_to_action.get(int(wparam))
                if action:
                    self._on_hotkey(action)
                return 0

            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    self._on_tray_action(TrayAction("toggle_popup"))
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_tray_context_menu()
                return 0

            if msg == self._taskbar_created_msg_id and self._taskbar_created_msg_id:
                self._tray_added = False
                self._add_or_update_tray_icon(add=True)
                return 0

            if msg == self._activate_msg_id and self._activate_msg_id:
                if self._on_activate_existing:
                    self._on_activate_existing()
                return 0

            if msg == WM_DESTROY:
                self._uninstall_input_hooks_on_loop()
                self._unregister_all_hotkeys_on_loop()
                try:
                    self._api.user32.RemoveClipboardFormatListener(hwnd)
                except Exception:
                    pass
                self._remove_tray_icon()
                self._api.user32.PostQuitMessage(0)
                return 0
        except Exception:
            logger.exception("Unhandled exception in Win32 WndProc (msg=0x%X)", msg)

        return self._api.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ------------------------------------------------------------------
    # Global hotkeys
    # ------------------------------------------------------------------
    def update_hotkeys(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        done = threading.Event()
        holder: List[HotkeyRegistrationResult] = []

        def _task() -> None:
            holder.append(self._apply_hotkeys_on_loop(dict(bindings)))
            done.set()

        self._post_to_loop(_task)
        done.wait(timeout=5.0)
        if holder:
            return holder[0]
        return HotkeyRegistrationResult(registered={}, failed={})

    def _unregister_all_hotkeys_on_loop(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        for hk_id in list(self._hotkey_id_to_action.keys()):
            self._api.user32.UnregisterHotKey(hwnd, hk_id)
        self._hotkey_id_to_action.clear()

    def _apply_hotkeys_on_loop(self, bindings: Dict[str, HotkeySpec]) -> HotkeyRegistrationResult:
        self._unregister_all_hotkeys_on_loop()
        registered: Dict[str, HotkeySpec] = {}
        failed: Dict[str, Tuple[HotkeySpec, str]] = {}
        hwnd = self._hwnd
        if not hwnd:
            return HotkeyRegistrationResult(registered=registered, failed=failed)

        for action, spec in bindings.items():
            try:
                fs_mods, vk = hotkey_spec_to_win32(spec)
            except ValueError as exc:
                failed[action] = (spec, str(exc))
                continue

            hk_id = self._next_hotkey_id
            self._next_hotkey_id += 1
            ctypes.set_last_error(0)
            if self._api.user32.RegisterHotKey(hwnd, hk_id, fs_mods, vk):
                self._hotkey_id_to_action[hk_id] = action
                registered[action] = spec
            else:
                err = ctypes.get_last_error()
                if err == 1409:
                    reason = "Already in use by another application"
                elif err == 5:
                    reason = "Access denied by Windows (restricted session or elevated conflict)"
                else:
                    reason = f"Windows error {err}"
                failed[action] = (spec, reason)
                logger.warning("Failed to register hotkey %s (%s): %s", action, spec.display(), reason)

        return HotkeyRegistrationResult(registered=registered, failed=failed)

    # ------------------------------------------------------------------
    # System tray icon & context menu
    # ------------------------------------------------------------------
    def _load_tray_icons(self) -> None:
        self._destroy_tray_icons()
        if self._active_ico_path and self._active_ico_path.exists():
            self._hicon_active = self._api.user32.LoadImageW(
                None,
                str(self._active_ico_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
        if self._paused_ico_path and self._paused_ico_path.exists():
            self._hicon_paused = self._api.user32.LoadImageW(
                None,
                str(self._paused_ico_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )

    def _destroy_tray_icons(self) -> None:
        for attr in ("_hicon_active", "_hicon_paused"):
            hicon = getattr(self, attr)
            if hicon:
                self._api.user32.DestroyIcon(hicon)
                setattr(self, attr, None)

    def _add_or_update_tray_icon(self, add: bool = False) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        with self._tray_lock:
            paused = self._tray_paused
            count = len(self._tray_entries)

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = (self._hicon_paused if paused else self._hicon_active) or 0
        status = "Paused" if paused else f"{count} item{'s' if count != 1 else ''} saved"
        nid.szTip = f"{APP_NAME} — {status}"[:127]

        cmd = NIM_ADD if (add or not self._tray_added) else NIM_MODIFY
        ctypes.set_last_error(0)
        if self._api.shell32.Shell_NotifyIconW(cmd, ctypes.byref(nid)):
            self._tray_added = True
        elif cmd == NIM_MODIFY:
            ctypes.set_last_error(0)
            if self._api.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                self._tray_added = True
            else:
                logger.warning("Shell_NotifyIconW(NIM_ADD) failed (err=%d)", ctypes.get_last_error())
        else:
            logger.warning("Shell_NotifyIconW(NIM_ADD) failed (err=%d)", ctypes.get_last_error())

    def _remove_tray_icon(self) -> None:
        if not self._tray_added or not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        self._api.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self._tray_added = False

    def update_tray_state(
        self,
        entries: List[ClipboardEntry],
        slot_labels: Dict[int, str],
        toggle_label: str,
        paused: bool,
        start_with_os: bool,
        snippets_count: int = 0,
        snippets_paused: bool = False,
    ) -> None:
        with self._tray_lock:
            self._tray_entries = list(entries)
            self._tray_slot_labels = dict(slot_labels)
            self._tray_toggle_label = toggle_label
            self._tray_paused = paused
            self._tray_start_with_os = start_with_os
            self._tray_snippets_count = snippets_count
            self._tray_snippets_paused = snippets_paused
        self._post_to_loop(lambda: self._add_or_update_tray_icon(add=False))

    def set_snippets(self, snippets: List[TextSnippet]) -> None:
        self._expander.set_snippets(snippets)

    def set_snippets_enabled(self, enabled: bool) -> None:
        self._expander.set_enabled(enabled)

    def _show_tray_context_menu(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        hmenu = self._api.user32.CreatePopupMenu()
        if not hmenu:
            return

        try:
            with self._tray_lock:
                entries = list(self._tray_entries)
                slot_labels = dict(self._tray_slot_labels)
                toggle_label = self._tray_toggle_label
                paused = self._tray_paused
                start_with_os = self._tray_start_with_os
                snippets_count = self._tray_snippets_count
                snippets_paused = self._tray_snippets_paused

            open_label = f"Open {APP_NAME}\t{toggle_label}" if toggle_label else f"Open {APP_NAME}"
            self._api.user32.AppendMenuW(hmenu, MF_STRING, MENU_ID_TOGGLE_POPUP, open_label)
            self._api.user32.SetMenuDefaultItem(hmenu, MENU_ID_TOGGLE_POPUP, 0)
            shortcuts_label = f"Text Shortcuts… ({snippets_count})" if snippets_count else "Text Shortcuts…"
            self._api.user32.AppendMenuW(hmenu, MF_STRING, MENU_ID_OPEN_SHORTCUTS, shortcuts_label)
            self._api.user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)

            max_slots = max(len(slot_labels), len(entries), 1)
            for slot_num in range(1, max_slots + 1):
                hotkey_lbl = slot_labels.get(slot_num, "")
                if slot_num <= len(entries):
                    preview = entries[slot_num - 1].single_line_preview(max_chars=38).replace("&", "&&")
                    text = f"{slot_num}. {preview}"
                    if hotkey_lbl:
                        text += f"\t{hotkey_lbl}"
                    self._api.user32.AppendMenuW(hmenu, MF_STRING, MENU_ID_SLOT_BASE + slot_num, text)
                else:
                    text = f"{slot_num}. (empty)"
                    if hotkey_lbl:
                        text += f"\t{hotkey_lbl}"
                    self._api.user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, MENU_ID_SLOT_BASE + slot_num, text)

            self._api.user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            pause_flags = MF_STRING | (MF_CHECKED if paused else 0)
            self._api.user32.AppendMenuW(hmenu, pause_flags, MENU_ID_TOGGLE_PAUSE, "Pause Clipboard Capture")
            snip_pause_flags = MF_STRING | (MF_CHECKED if snippets_paused else 0)
            self._api.user32.AppendMenuW(hmenu, snip_pause_flags, MENU_ID_TOGGLE_SNIPPETS_PAUSE, "Pause Text Shortcuts")
            clear_flags = MF_STRING | (0 if entries else MF_GRAYED)
            self._api.user32.AppendMenuW(hmenu, clear_flags, MENU_ID_CLEAR_HISTORY, "Clear History")
            self._api.user32.AppendMenuW(hmenu, MF_STRING, MENU_ID_SETTINGS, "Settings…")
            startup_flags = MF_STRING | (MF_CHECKED if start_with_os else 0)
            self._api.user32.AppendMenuW(hmenu, startup_flags, MENU_ID_TOGGLE_STARTUP, "Start with Windows")
            self._api.user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            self._api.user32.AppendMenuW(hmenu, MF_STRING, MENU_ID_QUIT, f"Quit {APP_NAME}")

            pt = wintypes.POINT()
            self._api.user32.GetCursorPos(ctypes.byref(pt))

            # Classic Win32 rule: SetForegroundWindow before TrackPopupMenu and
            # PostMessage(WM_NULL) after so clicking outside dismisses the menu reliably.
            self._api.user32.SetForegroundWindow(hwnd)
            cmd = self._api.user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            self._api.user32.PostMessageW(hwnd, WM_NULL, 0, 0)

            if cmd == MENU_ID_TOGGLE_POPUP:
                self._on_tray_action(TrayAction("toggle_popup"))
            elif cmd == MENU_ID_OPEN_SHORTCUTS:
                self._on_tray_action(TrayAction("open_shortcuts"))
            elif cmd == MENU_ID_TOGGLE_PAUSE:
                self._on_tray_action(TrayAction("toggle_pause"))
            elif cmd == MENU_ID_TOGGLE_SNIPPETS_PAUSE:
                self._on_tray_action(TrayAction("toggle_snippets_pause"))
            elif cmd == MENU_ID_CLEAR_HISTORY:
                self._on_tray_action(TrayAction("clear_history"))
            elif cmd == MENU_ID_SETTINGS:
                self._on_tray_action(TrayAction("open_settings"))
            elif cmd == MENU_ID_TOGGLE_STARTUP:
                self._on_tray_action(TrayAction("toggle_startup"))
            elif cmd == MENU_ID_QUIT:
                self._on_tray_action(TrayAction("quit"))
            elif MENU_ID_SLOT_BASE < cmd <= MENU_ID_SLOT_BASE + 9:
                self._on_tray_action(TrayAction("paste_slot", slot_number=cmd - MENU_ID_SLOT_BASE))
        finally:
            self._api.user32.DestroyMenu(hmenu)

    # ------------------------------------------------------------------
    # Clipboard access & self-change suppression
    # ------------------------------------------------------------------
    def _handle_clipboard_update(self) -> None:
        seq = int(self._api.user32.GetClipboardSequenceNumber())
        with self._suppress_lock:
            if self._suppressed_seq is not None and seq == self._suppressed_seq:
                self._suppressed_seq = None
                return

        text = self.get_clipboard_text()
        if not text:
            return

        now = time.monotonic()
        with self._suppress_lock:
            if now <= self._suppress_until and self._suppressed_text == text:
                return

        self._on_clipboard_text(text)

    def _open_clipboard_with_retry(self, retries: int = 12, base_delay: float = 0.01) -> bool:
        for attempt in range(retries):
            if self._api.user32.OpenClipboard(None):
                return True
            time.sleep(base_delay * (1 + attempt * 0.4))
        return False

    def get_clipboard_text(self) -> Optional[str]:
        if not self._api.user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        if not self._open_clipboard_with_retry():
            logger.debug("OpenClipboard failed when reading text.")
            return None
        try:
            handle = self._api.user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = self._api.kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self._api.kernel32.GlobalUnlock(handle)
        finally:
            self._api.user32.CloseClipboard()

    def set_clipboard_text(self, text: str, suppress_listener: bool = True) -> bool:
        encoded = (text + "\x00").encode("utf-16-le")
        if not self._open_clipboard_with_retry():
            logger.warning("OpenClipboard failed when writing text.")
            return False

        hmem = None
        try:
            if not self._api.user32.EmptyClipboard():
                return False
            hmem = self._api.kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            if not hmem:
                return False
            ptr = self._api.kernel32.GlobalLock(hmem)
            if not ptr:
                self._api.kernel32.GlobalFree(hmem)
                hmem = None
                return False
            try:
                ctypes.memmove(ptr, encoded, len(encoded))
            finally:
                self._api.kernel32.GlobalUnlock(hmem)

            if suppress_listener:
                with self._suppress_lock:
                    self._suppressed_text = text
                    self._suppress_until = time.monotonic() + 0.75

            result = self._api.user32.SetClipboardData(CF_UNICODETEXT, hmem)
            if not result:
                self._api.kernel32.GlobalFree(hmem)
                hmem = None
                return False
            # Ownership of hmem transferred to OS on success!
            hmem = None

            if suppress_listener:
                seq = int(self._api.user32.GetClipboardSequenceNumber())
                with self._suppress_lock:
                    self._suppressed_seq = seq
            return True
        finally:
            self._api.user32.CloseClipboard()
            if hmem is not None:
                self._api.kernel32.GlobalFree(hmem)

    # ------------------------------------------------------------------
    # Clean paste simulation (SendInput Ctrl+V)
    # ------------------------------------------------------------------
    def paste_text(
        self,
        text: str,
        target_window: Optional[int] = None,
        restore_text: Optional[str] = None,
    ) -> None:
        threading.Thread(
            target=self._execute_paste,
            args=(text, target_window, restore_text),
            name="BetterClipPasteWorker",
            daemon=True,
        ).start()

    def _execute_paste(
        self,
        text: str,
        target_window: Optional[int],
        restore_text: Optional[str],
    ) -> None:
        with self._paste_lock:
            # Cancel any pending clipboard restoration from an earlier rapid paste
            self._restore_gen += 1
            current_gen = self._restore_gen
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            if target_window and self._api.user32.IsWindow(target_window):
                self._api.user32.SetForegroundWindow(target_window)
                time.sleep(0.06)

            # Wait briefly for user to lift Alt/Shift/Win after tapping Ctrl+Alt+Shift+N.
            # Most taps release in 60-150ms, producing a completely conflict-free Ctrl+V.
            deadline = time.monotonic() + 0.28
            while time.monotonic() < deadline:
                if not (
                    _key_is_down(self._api, VK_MENU)
                    or _key_is_down(self._api, VK_SHIFT)
                    or _key_is_down(self._api, VK_LWIN)
                    or _key_is_down(self._api, VK_RWIN)
                ):
                    break
                time.sleep(0.01)

            if not self.set_clipboard_text(text, suppress_listener=True):
                logger.warning("Could not write slot text to clipboard before pasting.")
                return

            time.sleep(0.015)
            self._send_ctrl_v()

            if restore_text is not None and restore_text != text:
                timer = threading.Timer(
                    0.35,
                    self._restore_clipboard_if_current,
                    args=(current_gen, restore_text),
                )
                timer.daemon = True
                self._restore_timer = timer
                timer.start()

    def _restore_clipboard_if_current(self, gen: int, text: str) -> None:
        with self._paste_lock:
            if gen != self._restore_gen:
                return
            self.set_clipboard_text(text, suppress_listener=True)

    def _send_ctrl_v(self) -> None:
        inputs: List[INPUT] = []

        ctrl_down = _key_is_down(self._api, VK_CONTROL)
        if not ctrl_down:
            inputs.append(_make_key_input(self._api, VK_LCONTROL, key_up=False))

        # Holding Ctrl before releasing Alt prevents Windows from focusing the app menu bar.
        for vk in (VK_LMENU, VK_RMENU, VK_LSHIFT, VK_RSHIFT, VK_LWIN, VK_RWIN):
            if _key_is_down(self._api, vk):
                inputs.append(_make_key_input(self._api, vk, key_up=True))

        inputs.append(_make_key_input(self._api, VK_V, key_up=False))
        inputs.append(_make_key_input(self._api, VK_V, key_up=True))
        inputs.append(_make_key_input(self._api, VK_LCONTROL, key_up=True))
        if _key_is_down(self._api, VK_RCONTROL):
            inputs.append(_make_key_input(self._api, VK_RCONTROL, key_up=True))

        arr = (INPUT * len(inputs))(*inputs)
        sent = self._api.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            logger.warning(
                "SendInput sent %d/%d events (err=%d)",
                sent,
                len(inputs),
                ctypes.get_last_error(),
            )

    # ------------------------------------------------------------------
    # Low-level input hooks & live text shortcut expansion
    # ------------------------------------------------------------------
    def _install_input_hooks_on_loop(self) -> None:
        self._kbd_hook_proc = HOOKPROC(self._low_level_keyboard_proc)
        ctypes.set_last_error(0)
        hk = self._api.user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbd_hook_proc, None, 0)
        if hk:
            self._kbd_hook_handle = hk
        else:
            logger.warning(
                "SetWindowsHookExW(WH_KEYBOARD_LL) failed (err=%d); text shortcuts disabled.",
                ctypes.get_last_error(),
            )

        self._mouse_hook_proc = HOOKPROC(self._low_level_mouse_proc)
        ctypes.set_last_error(0)
        hm = self._api.user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_hook_proc, None, 0)
        if hm:
            self._mouse_hook_handle = hm
        else:
            logger.debug("SetWindowsHookExW(WH_MOUSE_LL) failed (err=%d).", ctypes.get_last_error())

    def _uninstall_input_hooks_on_loop(self) -> None:
        if self._kbd_hook_handle:
            self._api.user32.UnhookWindowsHookEx(self._kbd_hook_handle)
            self._kbd_hook_handle = None
        if self._mouse_hook_handle:
            self._api.user32.UnhookWindowsHookEx(self._mouse_hook_handle)
            self._mouse_hook_handle = None

    def _low_level_mouse_proc(self, ncode: int, wparam: int, lparam: int) -> int:
        try:
            if ncode >= 0 and wparam in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
                self._expander.reset()
        except Exception:
            pass
        return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

    def _translate_vk_to_char(self, vk: int, scan: int, fg_hwnd: int) -> Optional[str]:
        if vk in DELIMITER_VKS:
            return DELIMITER_VKS[vk]

        key_state = (ctypes.c_ubyte * 256)()
        if _key_is_down(self._api, VK_SHIFT):
            key_state[VK_SHIFT] = 0x80
        if _key_is_down(self._api, VK_LSHIFT):
            key_state[VK_LSHIFT] = 0x80
        if _key_is_down(self._api, VK_RSHIFT):
            key_state[VK_RSHIFT] = 0x80
        if self._api.user32.GetKeyState(VK_CAPITAL) & 0x0001:
            key_state[VK_CAPITAL] = 0x01
        if _key_is_down(self._api, VK_LCONTROL) and _key_is_down(self._api, VK_RMENU):
            key_state[VK_CONTROL] = 0x80
            key_state[VK_MENU] = 0x80
            key_state[VK_LCONTROL] = 0x80
            key_state[VK_RMENU] = 0x80

        thread_id = 0
        if fg_hwnd:
            pid = wintypes.DWORD(0)
            thread_id = int(self._api.user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid)))
        hkl = self._api.user32.GetKeyboardLayout(thread_id)

        buf = ctypes.create_unicode_buffer(8)
        # Flag 0x04 preserves Windows keyboard dead-key state (Win10 1607+ / Win11)
        rc = self._api.user32.ToUnicodeEx(vk, scan, key_state, buf, 8, 0x04, hkl)
        if rc == 1:
            ch = buf.value[0]
            if ch and (ch.isprintable() or ch in ("\t", "\n", "\r")):
                return ch
        return None

    def _low_level_keyboard_proc(self, ncode: int, wparam: int, lparam: int) -> int:
        try:
            if ncode < 0 or wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            if not self._expander.has_active_snippets():
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if kb.flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED):
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            vk = int(kb.vkCode)
            if vk in MODIFIER_VKS:
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            fg = int(self._api.user32.GetForegroundWindow() or 0)
            if fg != self._last_hook_hwnd:
                self._last_hook_hwnd = fg
                self._expander.reset()

            # Never expand text shortcuts inside BetterClip's own windows (e.g. while editing shortcuts)
            if fg and self._is_own_process_window(fg):
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            is_altgr = _key_is_down(self._api, VK_LCONTROL) and _key_is_down(self._api, VK_RMENU)
            if (
                _key_is_down(self._api, VK_CONTROL)
                or _key_is_down(self._api, VK_MENU)
                or _key_is_down(self._api, VK_LWIN)
                or _key_is_down(self._api, VK_RWIN)
            ) and not is_altgr:
                self._expander.reset()
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            if vk == VK_BACK:
                self._expander.on_backspace()
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            if vk in RESET_BUFFER_VKS:
                self._expander.reset()
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            ch = self._translate_vk_to_char(vk, int(kb.scanCode), fg)
            if ch is None:
                return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

            match = self._expander.on_char(ch)
            if match is not None:
                threading.Thread(
                    target=self._execute_expansion,
                    args=(match,),
                    name="BetterClipExpandWorker",
                    daemon=True,
                ).start()
                # Swallow the final trigger key (or delimiter) so it never flashes or submits forms
                return 1
        except Exception:
            logger.exception("Unhandled error in WH_KEYBOARD_LL hook")

        return self._api.user32.CallNextHookEx(None, ncode, wparam, lparam)

    def _send_backspaces(self, count: int) -> None:
        if count <= 0:
            return
        inputs: List[INPUT] = []
        # Ensure Shift isn't held during Backspace (some terminals map Shift+Backspace specially)
        for vk in (VK_LSHIFT, VK_RSHIFT):
            if _key_is_down(self._api, vk):
                inputs.append(_make_key_input(self._api, vk, key_up=True))
        for _ in range(count):
            inputs.append(_make_key_input(self._api, VK_BACK, key_up=False))
            inputs.append(_make_key_input(self._api, VK_BACK, key_up=True))
        arr = (INPUT * len(inputs))(*inputs)
        self._api.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def _send_unicode_text(self, text: str) -> None:
        if not text:
            return
        utf16 = text.encode("utf-16-le")
        code_units = struct.unpack(f"<{len(utf16) // 2}H", utf16)
        inputs: List[INPUT] = []
        for unit in code_units:
            down = INPUT()
            down.type = INPUT_KEYBOARD
            down.u.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
            up = INPUT()
            up.type = INPUT_KEYBOARD
            up.u.ki = KEYBDINPUT(
                wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
            )
            inputs.append(down)
            inputs.append(up)
        arr = (INPUT * len(inputs))(*inputs)
        sent = self._api.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        if sent != len(inputs):
            logger.warning("Unicode SendInput sent %d/%d events (err=%d)", sent, len(inputs), ctypes.get_last_error())

    def _execute_expansion(self, match: ExpansionMatch) -> None:
        with self._paste_lock:
            self._restore_gen += 1
            current_gen = self._restore_gen
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            if match.backspace_count > 0:
                self._send_backspaces(match.backspace_count)
                time.sleep(0.012)

            final_text = match.replacement + (" " if match.append_space else "")
            use_unicode_typing = (
                len(final_text) <= 80
                and "\n" not in final_text
                and "\r" not in final_text
                and "\t" not in final_text
            )

            if use_unicode_typing:
                # Direct Unicode SendInput — zero touch to the Windows clipboard!
                self._send_unicode_text(final_text)
            else:
                # Longer or multi-line expansions use suppressed Ctrl+V and restore clipboard
                prev_text = self.get_clipboard_text()
                if self.set_clipboard_text(final_text, suppress_listener=True):
                    time.sleep(0.015)
                    self._send_ctrl_v()
                    if prev_text is not None and prev_text != final_text:
                        timer = threading.Timer(
                            0.35,
                            self._restore_clipboard_if_current,
                            args=(current_gen, prev_text),
                        )
                        timer.daemon = True
                        self._restore_timer = timer
                        timer.start()

        if self._on_snippet_expanded is not None:
            try:
                self._on_snippet_expanded(match)
            except Exception:
                logger.exception("Error in on_snippet_expanded callback")

    # ------------------------------------------------------------------
    # Window focus & screen work area
    # ------------------------------------------------------------------
    def _window_class_name(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        n = self._api.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value if n > 0 else ""

    def _is_own_process_window(self, hwnd: int) -> bool:
        pid = wintypes.DWORD(0)
        self._api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()

    def capture_previous_window(self, ignore_hwnds: Tuple[int, ...] = ()) -> Optional[int]:
        ignore_set = {int(h) for h in ignore_hwnds if h}
        if self._hwnd:
            ignore_set.add(int(self._hwnd))

        fg = self._api.user32.GetForegroundWindow()
        if fg and int(fg) not in ignore_set and not self._is_own_process_window(fg):
            cls_name = self._window_class_name(fg)
            if cls_name not in IGNORED_WINDOW_CLASSES:
                return int(fg)

        # Fallback: if user clicked the taskbar tray icon, foreground is Shell_TrayWnd.
        # Walk Z-order to find the topmost visible normal user window.
        hwnd = self._api.user32.GetTopWindow(None)
        while hwnd:
            if (
                int(hwnd) not in ignore_set
                and not self._is_own_process_window(hwnd)
                and self._api.user32.IsWindowVisible(hwnd)
                and not self._api.user32.IsIconic(hwnd)
                and self._api.user32.GetWindowTextLengthW(hwnd) > 0
            ):
                cls_name = self._window_class_name(hwnd)
                if cls_name not in IGNORED_WINDOW_CLASSES:
                    return int(hwnd)
            hwnd = self._api.user32.GetWindow(hwnd, GW_HWNDNEXT)
        return None

    def get_work_area(self) -> Tuple[int, int, int, int]:
        rect = wintypes.RECT()
        if self._api.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return (rect.left, rect.top, rect.right, rect.bottom)
        return (0, 0, 1920, 1040)

    # ------------------------------------------------------------------
    # Windows Startup (HKCU Run registry key)
    # ------------------------------------------------------------------
    def is_startup_enabled(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_PATH, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, APP_NAME)
                return bool(val)
        except OSError:
            return False

    def set_startup_enabled(self, enabled: bool, launch_command: str) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                STARTUP_REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, launch_command)
                else:
                    try:
                        winreg.DeleteValue(key, APP_NAME)
                    except FileNotFoundError:
                        pass
            return True
        except OSError as exc:
            logger.warning("Could not update Windows startup setting: %s", exc)
            return False
