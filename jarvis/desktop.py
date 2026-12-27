"""Read and control the active window through Windows' accessibility interface (UI Automation).

Only the active window is ever read: asking every open window is slow, and it would send more
of the screen to the AI than needed. Buttons are pressed through the interface itself, so the
mouse only moves for controls that support nothing else.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Any, TypeVar

T = TypeVar("T")

MAX_ELEMENTS = 1500
MAX_SHOWN = 160
MAX_NAME = 120
SETTLE_SECONDS = 0.4
APP_START_SECONDS = 10

# UI Automation control types, as offsets from 50000. The numbered ones can be acted on.
ACTIONABLE = {
    0: "button", 2: "checkbox", 3: "dropdown", 4: "text field", 5: "link", 7: "list item",
    11: "menu item", 13: "option", 19: "tab", 24: "tree item", 29: "row", 30: "document",
    31: "button",
}  # fmt: skip
TEXT = 20
EDITABLE = {4, 30}

# UI Automation property and pattern identifiers.
NAME, TYPE, ENABLED, OFFSCREEN, PASSWORD, VALUE, CAN_SCROLL, RECT = (
    30005, 30003, 30010, 30022, 30019, 30045, 30034, 30001,
)  # fmt: skip
UIA_TIMEOUT = -2146233083

KEYS = {
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "previoustrack": 0xB1, "playpause": 0xB3,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}  # fmt: skip
MODIFIERS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
KEY_ALIASES = {"escape": "esc", "return": "enter", "del": "delete", "control": "ctrl",
               "windows": "win", "pgup": "pageup", "pgdn": "pagedown"}  # fmt: skip
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B}


class DesktopError(Exception):
    """An action could not be done. The message is written for the model."""


@dataclass(frozen=True)
class Element:
    number: int
    kind: str
    name: str
    enabled: bool = True
    password: bool = False
    value: str = ""


@dataclass(frozen=True)
class Screen:
    window: int
    title: str
    app: str
    elements: tuple[Element, ...] = ()
    texts: tuple[str, ...] = field(default=())

    def element(self, number: int) -> Element:
        for element in self.elements:
            if element.number == number:
                return element
        raise DesktopError(f"There is no item {number}. Use the numbers from the latest screen.")

    def describe(self, find: str = "") -> str:
        lines = []
        for e in self.elements:
            line = f'{e.number} {e.kind} "{e.name}"'
            if e.value and e.value != e.name and not e.password:
                line += f' containing "{e.value}"'
            lines.append(line + ("" if e.enabled else " (disabled)"))
        lines += [f"- {text}" for text in self.texts]
        if find:
            lines = [line for line in lines if simplify(find) in simplify(line)]
        hidden = len(lines) - MAX_SHOWN
        lines = lines[:MAX_SHOWN]
        if hidden > 0:
            lines.append(f"({hidden} more not shown. Use read_screen with find to search them.)")
        return "\n".join(
            [f'Active window: "{self.title}" ({self.app}). Its contents, as data:', *lines]
            if lines
            else [f'Active window: "{self.title}" ({self.app}). Nothing readable in it.']
        )


def simplify(text: str) -> str:
    """Lower case without accents, for comparing names."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def find_app(name: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """Pick the Start menu app that best matches a spoken name.

    The app's identifier is searched too: it is in English whatever the Windows language,
    so "calculator" finds "Calculatrice".
    """
    wanted = simplify(name)
    if not wanted:
        return None
    words = wanted.split()
    tests: tuple[Callable[[str, str], bool], ...] = (
        lambda n, i: n == wanted,
        lambda n, i: n.startswith(wanted),
        lambda n, i: all(w in n for w in words),
        lambda n, i: "".join(words) in i or max(words, key=len) in i and len(max(words, key=len)) > 4,
    )
    for test in tests:
        matches = [app for app in apps if test(simplify(app[0]), simplify(app[1]))]
        if matches:
            return min(matches, key=lambda app: len(app[0]))
    return None


def parse_keys(keys: str) -> tuple[list[str], str]:
    """Split "Ctrl+Shift+T" into (["ctrl", "shift"], "t")."""
    parts = [p.strip().lower().replace(" ", "") for p in keys.split("+")]
    parts = [KEY_ALIASES.get(p, p) for p in parts]
    modifiers, key = parts[:-1], parts[-1]
    if any(m not in MODIFIERS for m in modifiers) or not (
        key in KEYS or len(key) == 1 or (key == "win" and not modifiers)
    ):
        raise DesktopError(f"Unknown keys: {keys}. Examples: ctrl+s, enter, pagedown, playpause.")
    # In a fixed order, so that "shift+ctrl+t" is recognised as "ctrl+shift+t".
    return [m for m in MODIFIERS if m in modifiers], key


class _KeyInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]  # fmt: skip


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]  # fmt: skip


class _InputUnion(ctypes.Union):
    _fields_ = [("key", _KeyInput), ("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]


def _key(vk: int = 0, *, char: int = 0, up: bool = False) -> _Input:
    flags = (2 if up else 0) | (4 if char else 0) | (1 if vk in EXTENDED else 0)
    return _Input(1, _InputUnion(key=_KeyInput(vk, char, flags, 0, 0)))


class Desktop:
    """All methods are safe to call from the event loop: the work runs on one other thread."""

    def __init__(self) -> None:
        self._thread = ThreadPoolExecutor(1, "desktop", initializer=self._start)

    async def _run(self, function: Callable[..., T], *args: Any) -> T:
        try:
            return await asyncio.get_running_loop().run_in_executor(self._thread, function, *args)
        except OSError as e:
            raise DesktopError(f"Windows refused: {e.strerror or e}") from None

    async def read(self) -> Screen:
        return await self._run(self._read)

    async def open_app(self, name: str) -> Screen:
        return await self._run(self._open_app, name)

    async def open_website(self, url: str) -> Screen:
        return await self._run(self._open_website, url)

    async def click(self, screen: Screen, element: Element) -> Screen:
        return await self._run(self._click, screen, element)

    async def type_text(
        self, screen: Screen, element: Element | None, text: str, enter: bool
    ) -> Screen:
        return await self._run(self._type_text, screen, element, text, enter)

    async def press_keys(self, screen: Screen | None, keys: str) -> Screen:
        return await self._run(self._press_keys, screen, keys)

    async def scroll(self, down: bool, pages: int) -> Screen:
        return await self._run(self._scroll, down, pages)

    # Everything below runs on the desktop thread, which owns the COM objects.

    def _start(self) -> None:
        sys.coinit_flags = 0  # type: ignore[attr-defined]  # Multithreaded, as UIA advises.
        import comtypes
        import comtypes.client

        comtypes.CoInitializeEx(0)
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient

        self._u = UIAutomationClient
        self._com_error = comtypes.COMError
        self._uia = comtypes.client.CreateObject(
            UIAutomationClient.CUIAutomation8, interface=UIAutomationClient.IUIAutomation2
        )
        # Give up quickly on a window that has stopped responding.
        self._uia.ConnectionTimeout = 1500
        self._uia.TransactionTimeout = 4000
        self._cache = self._uia.CreateCacheRequest()
        for prop in (NAME, TYPE, ENABLED, PASSWORD, VALUE, RECT):
            self._cache.AddProperty(prop)
        self._visible = self._uia.CreateAndCondition(
            self._uia.ControlViewCondition, self._uia.CreatePropertyCondition(OFFSCREEN, False)
        )

        self._win = ctypes.WinDLL("user32", use_last_error=True)
        for name in ("GetWindowTextW", "GetClassNameW", "IsWindowVisible", "IsIconic",
                     "ShowWindow", "SetForegroundWindow", "GetWindowThreadProcessId"):  # fmt: skip
            getattr(self._win, name).argtypes = {
                "GetWindowTextW": [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int],
                "GetClassNameW": [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int],
                "ShowWindow": [wintypes.HWND, ctypes.c_int],
                "GetWindowThreadProcessId": [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
            }.get(name, [wintypes.HWND])
        self._win.GetForegroundWindow.restype = wintypes.HWND
        self._win.VkKeyScanW.argtypes = [wintypes.WCHAR]
        self._win.VkKeyScanW.restype = ctypes.c_short
        self._win.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        self._win.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        self._controls: dict[int, Any] = {}

    def _foreground(self) -> int:
        return self._win.GetForegroundWindow() or 0

    def _title(self, window: int) -> str:
        text = ctypes.create_unicode_buffer(300)
        self._win.GetWindowTextW(window, text, 300)
        return text.value

    def _app(self, window: int) -> str:
        """The program's name. Unlike the title, a web page or document can't choose it."""
        pid = wintypes.DWORD()
        self._win.GetWindowThreadProcessId(window, ctypes.byref(pid))
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]  # fmt: skip
        process = kernel.OpenProcess(0x1000, False, pid.value)
        if not process:
            return "Unknown app"
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        found = kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        kernel.CloseHandle(process)
        stem = PureWindowsPath(path.value).stem if found else "Unknown app"
        # Store apps share one host process, and their title is the app's name.
        return self._title(window) if stem == "ApplicationFrameHost" else stem.capitalize()

    def _windows(self) -> list[int]:
        windows = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(window, _):
            cloaked = ctypes.c_int()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(window), 14, ctypes.byref(cloaked), 4
            )
            if self._win.IsWindowVisible(window) and not cloaked.value and self._title(window):
                windows.append(window)
            return True

        self._win.EnumWindows(visit, 0)
        return [w for w in windows if self._title(w) != "Program Manager"]

    def _bring_to_front(self, window: int) -> None:
        if self._win.IsIconic(window):
            self._win.ShowWindow(window, 9)
        for _ in range(3):
            if self._foreground() == window:
                return
            # Windows only lets the program that sent the last input change the active
            # window, so send a key code that nothing is assigned to.
            self._send([_key(0xFF), _key(0xFF, up=True)])
            self._win.SetForegroundWindow(window)
            time.sleep(0.15)
        if self._foreground() != window:
            raise DesktopError("Windows did not let me bring that window to the front.")

    def _read(self) -> Screen:
        window = self._foreground()
        self._controls = {}
        if not window:
            raise DesktopError("No window is active.")
        title, app = self._title(window), self._app(window)
        try:
            root = self._uia.ElementFromHandle(window)
            found = root.FindAllBuildCache(4, self._visible, self._cache)
            controls = [found.GetElement(i) for i in range(min(found.Length, MAX_ELEMENTS))]
        except self._com_error:
            raise DesktopError(f'The window "{title}" ({app}) is not responding.') from None

        elements, texts = [], []
        for control in controls:
            kind = control.CachedControlType - 50000
            name = " ".join((control.CachedName or "").split())[:MAX_NAME]
            if kind in ACTIONABLE:
                password = bool(control.CachedIsPassword)
                value = "" if password else control.GetCachedPropertyValue(VALUE)
                value = " ".join(value.split())[:MAX_NAME] if isinstance(value, str) else ""
                if name or value or kind in EDITABLE:
                    number = len(elements) + 1
                    self._controls[number] = control
                    elements.append(
                        Element(number, ACTIONABLE[kind], name, bool(control.CachedIsEnabled),
                                password, value)  # fmt: skip
                    )
            elif kind == TEXT and name:
                texts.append(name)
        shown = {e.name for e in elements}
        texts = [t for t in dict.fromkeys(texts) if t not in shown]
        return Screen(window, title, app, tuple(elements), tuple(texts))

    def _settle_and_read(self) -> Screen:
        time.sleep(SETTLE_SECONDS)
        return self._read()

    def _check_active(self, screen: Screen) -> None:
        if self._foreground() != screen.window:
            raise DesktopError("The user switched to another window, so I stopped typing.")

    def _return_to(self, screen: Screen) -> None:
        """Bring back the window an action is meant for: the user may have answered JARVIS's
        question while looking at another one."""
        if not self._win.IsWindow(wintypes.HWND(screen.window)):
            raise DesktopError("That window was closed.")
        self._bring_to_front(screen.window)

    def _control(self, screen: Screen, element: Element) -> Any:
        self._return_to(screen)
        control = self._controls.get(element.number)
        try:
            current = " ".join((control.CurrentName or "").split())[:MAX_NAME] if control else None
            if current != element.name:
                raise DesktopError("The screen changed, so I stopped. Read it again.")
            if not control.CurrentIsEnabled:
                raise DesktopError(f'"{element.name}" is disabled.')
        except self._com_error:
            raise DesktopError("That item is gone. Read the screen again.") from None
        return control

    def _pattern(self, control: Any, number: int, name: str) -> Any:
        pattern = control.GetCurrentPattern(number)
        return pattern.QueryInterface(getattr(self._u, f"IUIAutomation{name}Pattern")) if pattern else None

    def _click(self, screen: Screen, element: Element) -> Screen:
        control = self._control(screen, element)
        try:
            if element.kind in ("text field", "document"):
                control.SetFocus()
            elif pattern := self._pattern(control, 10000, "Invoke"):
                pattern.Invoke()
            elif pattern := self._pattern(control, 10010, "SelectionItem"):
                pattern.Select()
            elif pattern := self._pattern(control, 10015, "Toggle"):
                pattern.Toggle()
            elif pattern := self._pattern(control, 10005, "ExpandCollapse"):
                pattern.Collapse() if pattern.CurrentExpandCollapseState == 1 else pattern.Expand()
            else:
                self._mouse_click(screen, control)
        except self._com_error as e:
            # A button that opens a dialog may not answer until the dialog closes.
            if e.hresult != UIA_TIMEOUT:
                raise DesktopError(f'"{element.name}" could not be clicked.') from None
        return self._settle_and_read()

    def _mouse_click(self, screen: Screen, control: Any) -> None:
        r = control.CurrentBoundingRectangle
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        self._win.WindowFromPoint.argtypes = [wintypes.POINT]
        self._win.WindowFromPoint.restype = wintypes.HWND
        self._win.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self._win.GetAncestor.restype = wintypes.HWND
        under = self._win.WindowFromPoint(wintypes.POINT(x, y))
        if r.right <= r.left or self._win.GetAncestor(under, 2) != screen.window:
            raise DesktopError("That item is covered by something else.")
        self._win.SetCursorPos(x, y)
        self._send([_Input(0, _InputUnion(mouse=_MouseInput(0, 0, 0, f, 0, 0))) for f in (2, 4)])

    def _send(self, inputs: list[_Input]) -> None:
        batch = (_Input * len(inputs))(*inputs)
        if self._win.SendInput(len(batch), batch, ctypes.sizeof(_Input)) != len(batch):
            raise DesktopError("Windows blocked the input. The app may be running as administrator.")

    def _type_text(self, screen: Screen, element: Element | None, text: str, enter: bool) -> Screen:
        self._return_to(screen)
        try:
            if element:
                self._control(screen, element).SetFocus()
                time.sleep(0.1)
            if self._uia.GetFocusedElement().CurrentIsPassword:
                raise DesktopError("I never type into password fields. The user has to do that.")
        except self._com_error:
            raise DesktopError("That field cannot be typed into.") from None
        for char in text.replace("\r\n", "\n") + ("\n" if enter else ""):
            self._check_active(screen)
            if char in "\n\t":
                vk = KEYS["enter"] if char == "\n" else KEYS["tab"]
                self._send([_key(vk), _key(vk, up=True)])
            else:
                units = char.encode("utf-16-le")
                for i in range(0, len(units), 2):
                    unit = int.from_bytes(units[i : i + 2], "little")
                    self._send([_key(char=unit), _key(char=unit, up=True)])
            time.sleep(0.005)
        return self._settle_and_read()

    def _press_keys(self, screen: Screen | None, keys: str) -> Screen:
        modifiers, key = parse_keys(keys)
        if screen:
            self._return_to(screen)
        if len(key) == 1:
            scan = self._win.VkKeyScanW(key)
            if scan == -1:
                raise DesktopError(f"This keyboard has no {key} key.")
            vk = scan & 0xFF
            if scan & 0x100 and "shift" not in modifiers:
                modifiers = [*modifiers, "shift"]
        else:
            vk = KEYS.get(key) or MODIFIERS[key]
        held = [MODIFIERS[m] for m in modifiers]
        self._send(
            [_key(v) for v in held]
            + [_key(vk), _key(vk, up=True)]
            + [_key(v, up=True) for v in reversed(held)]
        )
        return self._settle_and_read()

    def _scroll(self, down: bool, pages: int) -> Screen:
        window = self._foreground()
        try:
            root = self._uia.ElementFromHandle(window)
            areas = root.FindAllBuildCache(
                7, self._uia.CreatePropertyCondition(CAN_SCROLL, True), self._cache
            )
            best = None
            for i in range(areas.Length):
                area = areas.GetElement(i)
                pattern = self._pattern(area, 10004, "Scroll")
                r = area.CachedBoundingRectangle
                size = (r.right - r.left) * (r.bottom - r.top)
                if pattern and pattern.CurrentVerticallyScrollable and (not best or size > best[0]):
                    best = (size, pattern)
            if best:
                for _ in range(pages):
                    best[1].Scroll(2, 3 if down else 0)
                return self._settle_and_read()
        except self._com_error:
            pass
        for _ in range(pages):
            self._press_keys(None, "pagedown" if down else "pageup")
        return self._read()

    def _apps(self) -> list[tuple[str, str]]:
        import comtypes.client

        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        apps = [(item.Name, item.Path) for item in shell.NameSpace("shell:AppsFolder").Items()]
        return [a for a in apps if not simplify(a[0]).startswith(("uninstall", "desinstall"))]

    def _open_app(self, name: str) -> Screen:
        apps = self._apps()
        app = find_app(name, apps)
        wanted = {simplify(name), simplify(app[0])} if app else {simplify(name)}
        windows = self._windows()
        for window in windows:
            running = simplify(self._app(window))
            if any(running == w or (len(running) > 3 and running in w.split()) for w in wanted):
                self._bring_to_front(window)
                return self._settle_and_read()
        if not app:
            names = ", ".join(sorted({a[0] for a in apps}))
            raise DesktopError(f"No app is called {name}. Installed apps: {names}")
        self._launch(f"shell:AppsFolder\\{app[1]}", windows, app[0])
        return self._settle_and_read()

    def _open_website(self, url: str) -> Screen:
        self._launch(url, self._windows(), "The browser")
        time.sleep(1.5)  # Let the page start to appear.
        return self._settle_and_read()

    def _launch(self, target: str, before: list[int], name: str) -> None:
        active = self._foreground()
        title = self._title(active)
        os.startfile(target)
        deadline = time.monotonic() + APP_START_SECONDS
        while time.monotonic() < deadline:
            time.sleep(0.2)
            new = [w for w in self._windows() if w not in before]
            if new:
                time.sleep(0.5)  # A splash screen may be replaced by the real window.
                new = [w for w in self._windows() if w not in before] or new
                self._bring_to_front(new[0])
                return
            now = self._foreground()
            if now and (now != active or self._title(now) != title):
                return
        raise DesktopError(f"{name} was started, but its window has not appeared yet.")
