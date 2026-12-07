from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import struct
import time
import zlib

from PIL import ImageGrab

from .._contracts import Frame, RabbitError, Screen
from .._power import PowerRequest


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


class CursorImageInfo(ctypes.Structure):
    _fields_ = [("icon", wintypes.BOOL), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
                ("mask", wintypes.HANDLE), ("color", wintypes.HANDLE)]


class Bitmap(ctypes.Structure):
    _fields_ = [("type", wintypes.LONG), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("stride", wintypes.LONG), ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                ("pixels", ctypes.c_void_p)]


class PowerReasonDetail(ctypes.Structure):
    _fields_ = [("module", wintypes.HANDLE), ("identifier", ctypes.c_uint32),
                ("count", ctypes.c_uint32), ("strings", ctypes.POINTER(wintypes.LPWSTR))]


class PowerReason(ctypes.Union):
    _fields_ = [("simple", wintypes.LPWSTR), ("detail", PowerReasonDetail)]


class PowerReasonContext(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("reason", PowerReason)]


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
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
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
            "GetIconInfo": ([wintypes.HANDLE, ctypes.POINTER(CursorImageInfo)], wintypes.BOOL),
            "CopyImage": ([wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.HANDLE),
            "DestroyCursor": ([wintypes.HANDLE], wintypes.BOOL),
            "GetDC": ([wintypes.HWND], wintypes.HDC),
            "ReleaseDC": ([wintypes.HWND, wintypes.HDC], ctypes.c_int),
            "DrawIconEx": ([wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE,
                            ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.user, name)
            function.argtypes, function.restype = arguments, result
        self.shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
        self.shcore.GetScaleFactorForMonitor.restype = ctypes.c_long
        gdi_signatures = {
            "DeleteObject": ([wintypes.HANDLE], wintypes.BOOL),
            "GetObjectW": ([wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(Bitmap)], ctypes.c_int),
            "CreateCompatibleDC": ([wintypes.HDC], wintypes.HDC),
            "DeleteDC": ([wintypes.HDC], wintypes.BOOL),
            "CreateDIBSection": ([wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                  ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD], wintypes.HANDLE),
            "SelectObject": ([wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE),
            "GdiFlush": ([], wintypes.BOOL),
        }
        for name, (arguments, result) in gdi_signatures.items():
            function = getattr(self.gdi, name)
            function.argtypes, function.restype = arguments, result
        power_signatures = {
            "PowerCreateRequest": ([ctypes.POINTER(PowerReasonContext)], wintypes.HANDLE),
            "PowerSetRequest": ([wintypes.HANDLE, ctypes.c_int], wintypes.BOOL),
            "PowerClearRequest": ([wintypes.HANDLE, ctypes.c_int], wintypes.BOOL),
            "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
        }
        for name, (arguments, result) in power_signatures.items():
            function = getattr(self.kernel, name)
            function.argtypes, function.restype = arguments, result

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

    def keep_awake(self, display):
        context = PowerReasonContext(version=0, flags=1)
        context.reason.simple = "Rabbit desktop automation"
        handle = self.kernel.PowerCreateRequest(ctypes.byref(context))
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise RabbitError("platform_error", "Cannot create a Windows keep-awake request")
        active = []

        def release():
            nonlocal handle
            if not handle:
                return
            try:
                for kind in reversed(active[:]):
                    if self.kernel.PowerClearRequest(handle, kind):
                        active.remove(kind)
            finally:
                # Closing the owned handle also drops any remaining requests.
                if not self.kernel.CloseHandle(handle):
                    raise RabbitError("platform_error", "Cannot release the Windows keep-awake request")
                handle = None
                active.clear()

        request = PowerRequest(release)
        try:
            # SystemRequired = 1; DisplayRequired = 0. Request both for display.
            for kind in ((1, 0) if display else (1,)):
                if not self.kernel.PowerSetRequest(handle, kind):
                    raise RabbitError("platform_error", "Cannot enable the Windows keep-awake request")
                active.append(kind)
        except BaseException:
            request.release()
            raise
        return request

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
        if not self.user.GetCursorInfo(ctypes.byref(cursor)) or not cursor.cursor:
            return 0
        try:
            if not self.user.GetIconInfoExW(cursor.cursor, ctypes.byref(info)):
                return 0
            return info.resource
        finally:
            if info.mask:
                self.gdi.DeleteObject(info.mask)
            if info.color:
                self.gdi.DeleteObject(info.color)

    def cursor_hash(self):
        with self._dpi():
            return self._cursor_hash()

    def _cursor_snapshot(self):
        for attempt in range(3):
            cursor = CursorInfo(size=ctypes.sizeof(CursorInfo))
            ctypes.set_last_error(0)
            if not self.user.GetCursorInfo(ctypes.byref(cursor)):
                code = ctypes.get_last_error()
                raise RabbitError("platform_error", f"Cannot inspect the Windows cursor (GetCursorInfo, WinError {code})")
            # Retained hidden handles remain inspectable, but are not ours to own.
            if not cursor.cursor:
                raise RabbitError("unsupported", "Windows did not expose a cursor image")
            ctypes.set_last_error(0)
            # IMAGE_CURSOR, original dimensions, no COPYRETURNORG/COPYDELETEORG:
            # always acquire a private copy without modifying the game's cursor.
            snapshot = self.user.CopyImage(cursor.cursor, 2, 0, 0, 0)
            if snapshot:
                return snapshot
            code = ctypes.get_last_error()
            # Reacquire only when the borrowed handle disappeared during copying.
            if code not in (6, 1402, 1414) or attempt == 2:
                raise RabbitError("platform_error", f"Cannot copy the Windows cursor image (CopyImage, WinError {code})")

    def _cursor_hash(self):
        info = CursorImageInfo()
        snapshot = screen = memory = bitmap = previous = None
        invalid_object = ctypes.c_void_p(-1).value
        try:
            snapshot = self._cursor_snapshot()
            ctypes.set_last_error(0)
            if not self.user.GetIconInfo(snapshot, ctypes.byref(info)):
                code = ctypes.get_last_error()
                raise RabbitError("platform_error", f"Cannot read the Windows cursor image (GetIconInfo, WinError {code})")
            source = info.color or info.mask
            if not source:
                raise RabbitError("unsupported", "Windows cursor has no image bitmap")
            bounds = Bitmap()
            if self.gdi.GetObjectW(source, ctypes.sizeof(bounds), ctypes.byref(bounds)) != ctypes.sizeof(bounds):
                raise RabbitError("platform_error", "Cannot read Windows cursor bitmap dimensions")
            width, height = bounds.width, bounds.height
            if not info.color:
                # Monochrome cursors stack the AND and XOR masks vertically.
                if height % 2:
                    raise RabbitError("unsupported", "Invalid monochrome Windows cursor bitmap")
                height //= 2
            if not 0 < width <= 4096 or not 0 < height <= 4096:
                raise RabbitError("unsupported", "Windows cursor bitmap is too large or empty")
            screen = self.user.GetDC(None)
            memory = self.gdi.CreateCompatibleDC(screen) if screen else None
            if not screen or not memory:
                raise RabbitError("platform_error", "Cannot create Windows cursor drawing context")
            dib = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0))
            pixels = ctypes.c_void_p()
            bitmap = self.gdi.CreateDIBSection(screen, dib, 0, ctypes.byref(pixels), None, 0)
            if not bitmap or not pixels.value:
                raise RabbitError("platform_error", "Cannot allocate Windows cursor image")
            previous = self.gdi.SelectObject(memory, bitmap)
            if not previous or previous == invalid_object:
                raise RabbitError("platform_error", "Cannot select Windows cursor bitmap")
            result = zlib.crc32(struct.pack("<IIdd", width, height, float(info.x), float(info.y)))
            size = width * height * 4
            # Render on both backgrounds to retain transparency and monochrome
            # inversion, without desktop content or undefined GDI alpha bytes.
            for background in (b"\0\0\0\xff", b"\xff\xff\xff\xff"):
                ctypes.memmove(pixels, background * (width * height), size)
                ctypes.set_last_error(0)
                if not self.user.DrawIconEx(memory, 0, 0, snapshot, width, height, 0, None, 3):
                    code = ctypes.get_last_error()
                    raise RabbitError("platform_error", f"Cannot draw the Windows cursor image (DrawIconEx, WinError {code})")
                if not self.gdi.GdiFlush():
                    raise RabbitError("platform_error", "Cannot flush Windows cursor drawing")
                rgba = bytearray(ctypes.string_at(pixels, size))
                for offset in range(0, size, 4):
                    rgba[offset], rgba[offset + 2] = rgba[offset + 2], rgba[offset]
                    rgba[offset + 3] = 255
                result = zlib.crc32(rgba, result)
            return result
        finally:
            if previous and previous != invalid_object:
                self.gdi.SelectObject(memory, previous)
            if bitmap:
                self.gdi.DeleteObject(bitmap)
            if memory:
                self.gdi.DeleteDC(memory)
            if screen:
                self.user.ReleaseDC(None, screen)
            if info.mask:
                self.gdi.DeleteObject(info.mask)
            if info.color:
                self.gdi.DeleteObject(info.color)
            if snapshot:
                self.user.DestroyCursor(snapshot)