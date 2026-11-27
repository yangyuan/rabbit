from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import time

from PIL import ImageGrab

from .._contracts import Frame, RabbitError, Screen


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class KeyboardInput(ctypes.Structure):
    _fields_ = [("key", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class HardwareInput(ctypes.Structure):
    _fields_ = [("message", wintypes.DWORD), ("low", wintypes.WORD), ("high", wintypes.WORD)]


class InputData(ctypes.Union):
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyboardInput), ("hardware", HardwareInput)]


class Input(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", wintypes.DWORD), ("data", InputData)]


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("bounds", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


class CursorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("cursor", wintypes.HANDLE), ("position", wintypes.POINT)]


class IconInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("icon", wintypes.BOOL),
                ("x", wintypes.DWORD), ("y", wintypes.DWORD),
                ("mask", wintypes.HANDLE), ("color", wintypes.HANDLE),
                ("resource", wintypes.WORD), ("module", wintypes.WCHAR * 260),
                ("name", wintypes.WCHAR * 260)]


NAMED_KEYS = {
    "enter": 0x0D, "return": 0x0D, "escape": 0x1B, "esc": 0x1B,
    "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
    "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "shift": 0x10, "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "option": 0x12, "meta": 0x5B, "win": 0x5B,
    "cmd": 0x5B, "command": 0x5B, "capslock": 0x14,
    "printscreen": 0x2C, "pause": 0x13,
}
NAMED_KEYS.update({f"f{index}": 0x6F + index for index in range(1, 25)})


class Backend:
    def __init__(self):
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self.shcore = ctypes.WinDLL("shcore", use_last_error=True)
        self._enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)
        signatures = {
            "SetThreadDpiAwarenessContext": ([ctypes.c_void_p], ctypes.c_void_p),
            "MonitorFromPoint": ([wintypes.POINT, wintypes.DWORD], wintypes.HANDLE),
            "MonitorFromWindow": ([wintypes.HWND, wintypes.DWORD], wintypes.HANDLE),
            "GetMonitorInfoW": ([wintypes.HANDLE, ctypes.POINTER(MonitorInfo)], wintypes.BOOL),
            "SendInput": ([wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int], wintypes.UINT),
            "GetCursorPos": ([ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
            "GetForegroundWindow": ([], wintypes.HWND),
            "GetWindowThreadProcessId": ([wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
            "GetKeyboardLayout": ([wintypes.DWORD], wintypes.HANDLE),
            "VkKeyScanExW": ([wintypes.WCHAR, wintypes.HANDLE], ctypes.c_short),
            "GetDoubleClickTime": ([], wintypes.UINT),
            "FindWindowW": ([wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND),
            "EnumWindows": ([self._enum_callback, ctypes.c_ssize_t], wintypes.BOOL),
            "GetWindowTextLengthW": ([wintypes.HWND], ctypes.c_int),
            "GetWindowTextW": ([wintypes.HWND, ctypes.POINTER(wintypes.WCHAR), ctypes.c_int], ctypes.c_int),
            "IsWindow": ([wintypes.HWND], wintypes.BOOL),
            "GetWindowRect": ([wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
            "GetCursorInfo": ([ctypes.POINTER(CursorInfo)], wintypes.BOOL),
            "GetIconInfoExW": ([wintypes.HANDLE, ctypes.POINTER(IconInfo)], wintypes.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.user, name)
            function.argtypes, function.restype = arguments, result
        self.shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
        self.shcore.GetScaleFactorForMonitor.restype = ctypes.c_long
        self.gdi.DeleteObject.argtypes = [wintypes.HANDLE]
        self.gdi.DeleteObject.restype = wintypes.BOOL

    @contextmanager
    def _dpi(self):
        previous = self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        if not previous:
            raise RabbitError("platform_error", "Cannot establish a DPI-aware calling thread")
        try:
            yield
        finally:
            self.user.SetThreadDpiAwarenessContext(previous)

    def _primary(self):
        return self.user.MonitorFromPoint(wintypes.POINT(0, 0), 1)

    def _screen(self):
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        factor = ctypes.c_int()
        monitor = self._primary()
        if not self.user.GetMonitorInfoW(monitor, ctypes.byref(info)) or self.shcore.GetScaleFactorForMonitor(monitor, ctypes.byref(factor)) < 0:
            raise RabbitError("platform_error", "Cannot read primary display geometry")
        width, height = info.bounds.right - info.bounds.left, info.bounds.bottom - info.bounds.top
        if min(width, height, factor.value) <= 0:
            raise RabbitError("platform_error", "Invalid primary display geometry")
        return Screen(round(width * 100 / factor.value), round(height * 100 / factor.value), width, height)

    def screen(self):
        with self._dpi():
            return self._screen()

    def permissions(self):
        return True, True, True

    def _send(self, events):
        if not events:
            return
        values = (Input * len(events))(*events)
        if self.user.SendInput(len(events), values, ctypes.sizeof(Input)) != len(events):
            raise RabbitError("permission_denied", "Windows rejected input; the target may be elevated or protected")

    @staticmethod
    def _key(key, flags=0, scan=0):
        event = Input(type=1)
        event.keyboard = KeyboardInput(key, scan, flags, 0, 0)
        return event

    def _tap(self, keys):
        releases = [self._key(key, 2) for key in reversed(keys)]
        try:
            self._send([self._key(key) for key in keys])
            time.sleep(0.01)
        finally:
            self._send(releases)

    def press(self, chord):
        name = chord.key.lower()
        modifiers = 0
        if name in NAMED_KEYS:
            key = NAMED_KEYS[name]
        else:
            character = chord.key
            if len(character) != 1 or ord(character) > 65535:
                raise RabbitError("unsupported", "Unknown physical key; use input() for Unicode text")
            if (chord.control or chord.alt or chord.meta) and "A" <= character <= "Z":
                character = character.lower()
            focused = self.user.GetForegroundWindow()
            thread = self.user.GetWindowThreadProcessId(focused, None) if focused else 0
            mapping = self.user.VkKeyScanExW(character, self.user.GetKeyboardLayout(thread))
            if mapping == -1:
                raise RabbitError("unsupported", "The active keyboard layout cannot produce this key; use input()")
            key, modifiers = mapping & 255, (mapping >> 8) & 7
        keys = []
        for active, modifier in ((chord.control or modifiers & 2, 0x11), (chord.alt or modifiers & 4, 0x12),
                                 (chord.shift or modifiers & 1, 0x10), (chord.meta, 0x5B)):
            if active and modifier != key:
                keys.append(modifier)
        self._tap([*keys, key])

    def input(self, value):
        encoded = value.encode("utf-16-le")
        events = []
        for offset in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[offset:offset + 2], "little")
            events.extend((self._key(0, 4, unit), self._key(0, 6, unit)))
        self._send(events)

    def press_native(self, code):
        self._tap([code])

    def move(self, x, y):
        with self._dpi():
            display = self._screen()
            pixel_x = min(display.pixel_width - 1, max(0, x * display.pixel_width / display.width))
            pixel_y = min(display.pixel_height - 1, max(0, y * display.pixel_height / display.height))
            event = Input(type=0)
            event.mouse = MouseInput(round(pixel_x * 65535 / max(1, display.pixel_width - 1)),
                                     round(pixel_y * 65535 / max(1, display.pixel_height - 1)), 0, 0x8001, 0, 0)
            self._send([event])

    def position(self):
        with self._dpi():
            point = wintypes.POINT()
            if not self.user.GetCursorPos(ctypes.byref(point)):
                raise RabbitError("platform_error", "Cannot read pointer position")
            if self.user.MonitorFromPoint(point, 0) != self._primary():
                raise RabbitError("unsupported", "Pointer is outside the primary display")
            display = self._screen()
            return point.x * display.width / display.pixel_width, point.y * display.height / display.pixel_height

    def click(self, button, count):
        down, up = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}[button]
        for index in range(count):
            events = []
            for flags in (down, up):
                event = Input(type=0)
                event.mouse = MouseInput(0, 0, 0, flags, 0, 0)
                events.append(event)
            try:
                self._send(events)
            except RabbitError:
                self._send(events[1:])
                raise
            if index + 1 < count:
                time.sleep(min(0.05, self.user.GetDoubleClickTime() / 2000))

    def scroll(self, horizontal, vertical):
        events = []
        for amount, flags in ((vertical, 0x0800), (horizontal, 0x1000)):
            if amount:
                event = Input(type=0)
                event.mouse = MouseInput(0, 0, round(amount * 120), flags, 0, 0)
                events.append(event)
        self._send(events)

    def capture(self):
        with self._dpi():
            image = ImageGrab.grab(all_screens=False, include_layered_windows=True).convert("RGBA")
            return Frame(image.width, image.height, image.tobytes())

    def _window(self, handle):
        if not handle:
            return None
        process = wintypes.DWORD()
        if not self.user.GetWindowThreadProcessId(handle, ctypes.byref(process)):
            return None
        return handle, process.value

    def find_window(self, title, class_name, bundle_id=""):
        if bundle_id:
            raise RabbitError("unsupported", "Bundle ID selectors are macOS-specific")
        return self._window(self.user.FindWindowW(class_name or None, title or None))

    def list_windows(self):
        windows = []
        errors = []

        def collect(handle, parameter):
            try:
                window = self._window(handle)
                if window is None:
                    return True
                length = min(32767, max(0, self.user.GetWindowTextLengthW(handle)))
                title = ctypes.create_unicode_buffer(length + 1)
                self.user.GetWindowTextW(handle, title, length + 1)
                if self._window(handle) == window:
                    windows.append({"window": window, "title": title.value, "pid": window[1]})
                return True
            except BaseException as error:
                errors.append(error)
                return False

        callback = self._enum_callback(collect)
        succeeded = self.user.EnumWindows(callback, 0)
        if errors:
            raise errors[0]
        if not succeeded:
            raise RabbitError("platform_error", "Cannot enumerate desktop windows")
        return windows

    def focused_window(self):
        return self._window(self.user.GetForegroundWindow())

    def window_rect(self, window):
        handle, process = window
        if not self.user.IsWindow(handle) or self._window(handle) != (handle, process):
            raise RabbitError("stale_window", "Window no longer exists")
        with self._dpi():
            if self.user.MonitorFromWindow(handle, 0) != self._primary():
                raise RabbitError("unsupported", "Window is outside the primary display")
            bounds = wintypes.RECT()
            if not self.user.GetWindowRect(handle, ctypes.byref(bounds)):
                raise RabbitError("stale_window", "Cannot read window geometry")
            display = self._screen()
            scale_x, scale_y = display.width / display.pixel_width, display.height / display.pixel_height
            return bounds.left * scale_x, bounds.top * scale_y, (bounds.right - bounds.left) * scale_x, (bounds.bottom - bounds.top) * scale_y

    def cursor_id(self):
        cursor = CursorInfo(size=ctypes.sizeof(CursorInfo))
        info = IconInfo(size=ctypes.sizeof(IconInfo))
        if not self.user.GetCursorInfo(ctypes.byref(cursor)) or not self.user.GetIconInfoExW(cursor.cursor, ctypes.byref(info)):
            raise RabbitError("platform_error", "Cannot inspect the cursor")
        if info.mask:
            self.gdi.DeleteObject(info.mask)
        if info.color:
            self.gdi.DeleteObject(info.color)
        if not info.resource:
            raise RabbitError("unsupported", "The cursor has no resource identifier")
        return info.resource