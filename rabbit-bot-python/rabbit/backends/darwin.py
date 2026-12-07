from contextlib import closing, contextmanager
import ctypes
import ctypes.util
import logging
import math
import struct
import time
import weakref
import zlib

from .._contracts import Frame, RabbitError, Screen
from .._power import PowerRequest


class Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class Rect(ctypes.Structure):
    _fields_ = [("origin", Point), ("size", Size)]


class Window:
    def __init__(self, pointer, release):
        self.pointer = pointer
        self._finalizer = weakref.finalize(self, release, pointer)


NAMED_KEYS = {
    "enter": 0x24, "return": 0x24, "tab": 0x30, "space": 0x31, "backspace": 0x33,
    "escape": 0x35, "esc": 0x35, "meta": 0x37, "cmd": 0x37, "command": 0x37,
    "win": 0x37, "shift": 0x38, "capslock": 0x39, "alt": 0x3A, "option": 0x3A,
    "ctrl": 0x3B, "control": 0x3B, "delete": 0x75, "home": 0x73, "end": 0x77,
    "pageup": 0x74, "pagedown": 0x79, "left": 0x7B, "right": 0x7C, "down": 0x7D, "up": 0x7E,
}
NAMED_KEYS.update(zip((f"f{index}" for index in range(1, 21)),
                     (0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D,
                      0x67, 0x6F, 0x69, 0x6B, 0x71, 0x6A, 0x40, 0x4F, 0x50, 0x5A)))


def library(name):
    path = ctypes.util.find_library(name)
    if not path:
        raise RabbitError("unsupported", f"The {name} framework is unavailable")
    return ctypes.CDLL(path)


def bind(handle, name, result, arguments):
    function = getattr(handle, name)
    function.restype, function.argtypes = result, arguments
    return function


class Backend:
    def __init__(self):
        self._input_warning_emitted = False
        self.cg = library("CoreGraphics")
        self.cf = library("CoreFoundation")
        self.ax = library("ApplicationServices")
        self.carbon = library("Carbon")
        self.appkit = library("AppKit")
        self.iokit = library("IOKit")
        self.objc = library("objc")
        pointer, uint32, uint64 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64
        int32, int64 = ctypes.c_int32, ctypes.c_int64
        self.objc_class = bind(self.objc, "objc_getClass", pointer, [ctypes.c_char_p])
        self.objc_selector = bind(self.objc, "sel_registerName", pointer, [ctypes.c_char_p])
        self.objc_message = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", self.objc))
        self.objc_pid = ctypes.CFUNCTYPE(int32, pointer, pointer)(("objc_msgSend", self.objc))
        self.objc_message_pid = ctypes.CFUNCTYPE(pointer, pointer, pointer, int32)(("objc_msgSend", self.objc))
        self.objc_responds = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer, pointer)(("objc_msgSend", self.objc))
        self.objc_point = ctypes.CFUNCTYPE(Point, pointer, pointer)(("objc_msgSend", self.objc))
        self.objc_image = ctypes.CFUNCTYPE(pointer, pointer, pointer, pointer, pointer, pointer)(("objc_msgSend", self.objc))
        self.pool_push = bind(self.objc, "objc_autoreleasePoolPush", pointer, [])
        self.pool_pop = bind(self.objc, "objc_autoreleasePoolPop", None, [pointer])
        self.release = bind(self.cf, "CFRelease", None, [pointer])
        self.retain = bind(self.cf, "CFRetain", pointer, [pointer])
        self.type_id = bind(self.cf, "CFGetTypeID", uint64, [pointer])
        self.array_type = bind(self.cf, "CFArrayGetTypeID", uint64, [])
        self.string_type = bind(self.cf, "CFStringGetTypeID", uint64, [])
        self.array_count = bind(self.cf, "CFArrayGetCount", int64, [pointer])
        self.array_at = bind(self.cf, "CFArrayGetValueAtIndex", pointer, [pointer, int64])
        self.dictionary_value = bind(self.cf, "CFDictionaryGetValue", pointer, [pointer, pointer])
        self.number_value = bind(self.cf, "CFNumberGetValue", ctypes.c_bool, [pointer, int32, pointer])
        self.string_create = bind(self.cf, "CFStringCreateWithCString", pointer, [pointer, ctypes.c_char_p, uint32])
        self.power_create = bind(self.iokit, "IOPMAssertionCreateWithName", int32, [pointer, uint32, pointer, ctypes.POINTER(uint32)])
        self.power_release = bind(self.iokit, "IOPMAssertionRelease", int32, [uint32])
        self.string_compare = bind(self.cf, "CFStringCompare", int64, [pointer, pointer, uint64])
        self.string_length = bind(self.cf, "CFStringGetLength", int64, [pointer])
        self.string_capacity = bind(self.cf, "CFStringGetMaximumSizeForEncoding", int64, [int64, uint32])
        self.string_copy = bind(self.cf, "CFStringGetCString", ctypes.c_bool, [pointer, pointer, int64, uint32])
        self.data_bytes = bind(self.cf, "CFDataGetBytePtr", pointer, [pointer])
        self.main_display = bind(self.cg, "CGMainDisplayID", uint32, [])
        self.display_bounds = bind(self.cg, "CGDisplayBounds", Rect, [uint32])
        self.display_mode = bind(self.cg, "CGDisplayCopyDisplayMode", pointer, [uint32])
        self.pixel_width = bind(self.cg, "CGDisplayModeGetPixelWidth", uint64, [pointer])
        self.pixel_height = bind(self.cg, "CGDisplayModeGetPixelHeight", uint64, [pointer])
        self.input_access = bind(self.cg, "CGPreflightPostEventAccess", ctypes.c_bool, [])
        self.capture_access = bind(self.cg, "CGPreflightScreenCaptureAccess", ctypes.c_bool, [])
        self.ax_access = bind(self.ax, "AXIsProcessTrusted", ctypes.c_bool, [])
        self.event_create = bind(self.cg, "CGEventCreate", pointer, [pointer])
        self.event_position = bind(self.cg, "CGEventGetLocation", Point, [pointer])
        self.mouse_event = bind(self.cg, "CGEventCreateMouseEvent", pointer, [pointer, uint32, Point, uint32])
        self.key_event = bind(self.cg, "CGEventCreateKeyboardEvent", pointer, [pointer, ctypes.c_uint16, ctypes.c_bool])
        self.event_post = bind(self.cg, "CGEventPost", None, [uint32, pointer])
        self.event_flags = bind(self.cg, "CGEventSetFlags", None, [pointer, uint64])
        self.event_field = bind(self.cg, "CGEventSetIntegerValueField", None, [pointer, uint32, int64])
        self.event_text = bind(self.cg, "CGEventKeyboardSetUnicodeString", None, [pointer, uint64, pointer])
        self.scroll_event = bind(self.cg, "CGEventCreateScrollWheelEvent2", pointer, [pointer, uint32, uint32, int32, int32, int32])
        self.capture_display = bind(self.cg, "CGDisplayCreateImage", pointer, [uint32]) if hasattr(self.cg, "CGDisplayCreateImage") else None
        self.image_width = bind(self.cg, "CGImageGetWidth", uint64, [pointer])
        self.image_height = bind(self.cg, "CGImageGetHeight", uint64, [pointer])
        self.color_space = bind(self.cg, "CGColorSpaceCreateWithName", pointer, [pointer])
        self.bitmap_context = bind(self.cg, "CGBitmapContextCreate", pointer, [pointer, uint64, uint64, uint64, uint64, pointer, uint32])
        self.draw_image = bind(self.cg, "CGContextDrawImage", None, [pointer, Rect, pointer])
        self.window_info = bind(self.cg, "CGWindowListCopyWindowInfo", pointer, [uint32, uint32])
        self.window_pid_key = ctypes.c_void_p.in_dll(self.cg, "kCGWindowOwnerPID")
        self.srgb = ctypes.c_void_p.in_dll(self.cg, "kCGColorSpaceSRGB")
        self.ax_application = bind(self.ax, "AXUIElementCreateApplication", pointer, [int32])
        self.ax_timeout = bind(self.ax, "AXUIElementSetMessagingTimeout", int32, [pointer, ctypes.c_float])
        self.ax_attribute = bind(self.ax, "AXUIElementCopyAttributeValue", int32, [pointer, pointer, ctypes.POINTER(pointer)])
        self.ax_value = bind(self.ax, "AXValueGetValue", ctypes.c_bool, [pointer, uint32, pointer])
        self.ax_value_type = bind(self.ax, "AXValueGetTypeID", uint64, [])
        self.layout_source = bind(self.carbon, "TISCopyCurrentKeyboardLayoutInputSource", pointer, [])
        self.layout_property = bind(self.carbon, "TISGetInputSourceProperty", pointer, [pointer, pointer])
        self.layout_key = ctypes.c_void_p.in_dll(self.carbon, "kTISPropertyUnicodeKeyLayoutData")
        self.keyboard_type = bind(self.carbon, "LMGetKbdType", ctypes.c_uint8, [])
        self.translate_key = bind(self.carbon, "UCKeyTranslate", int32, [pointer, ctypes.c_uint16, ctypes.c_uint16,
            uint32, uint32, uint32, ctypes.POINTER(uint32), uint32, ctypes.POINTER(uint32), pointer])

    @contextmanager
    def _owned(self, pointer):
        try:
            yield pointer
        finally:
            if pointer:
                self.release(pointer)

    @contextmanager
    def _string(self, value):
        pointer = self.string_create(None, value.encode("utf-8"), 0x08000100)
        if not pointer:
            raise RabbitError("platform_error", "Cannot allocate a native string")
        with self._owned(pointer):
            yield pointer

    def screen(self):
        display = self.main_display()
        bounds = self.display_bounds(display)
        with self._owned(self.display_mode(display)) as mode:
            if not mode:
                raise RabbitError("platform_error", "Cannot read primary display geometry")
            return Screen(round(bounds.size.width), round(bounds.size.height), self.pixel_width(mode), self.pixel_height(mode))

    def permissions(self):
        return bool(self.input_access()), bool(self.capture_access()), bool(self.ax_access())

    def keep_awake(self, display):
        assertions = []

        def release():
            for identifier in reversed(assertions[:]):
                if self.power_release(identifier) == 0:
                    assertions.remove(identifier)
            if assertions:
                raise RabbitError("platform_error", "Cannot release a macOS keep-awake assertion")

        request = PowerRequest(release)
        try:
            types = ["PreventUserIdleSystemSleep"]
            if display:
                types.append("PreventUserIdleDisplaySleep")
            with self._string("Rabbit desktop automation") as reason:
                for kind in types:
                    with self._string(kind) as assertion_type:
                        identifier = ctypes.c_uint32()
                        if self.power_create(assertion_type, 255, reason, ctypes.byref(identifier)) != 0:
                            raise RabbitError("platform_error", "Cannot create a macOS keep-awake assertion")
                        assertions.append(identifier.value)
        except BaseException:
            request.release()
            raise
        return request

    def _require_input(self):
        if not self._input_warning_emitted and not self.input_access():
            self._input_warning_emitted = True
            logging.getLogger(__name__).warning(
                "macOS input preflight did not confirm permission; attempting input anyway. "
                "If input has no effect, enable the app running this script in System Settings > "
                "Privacy & Security > Device Control and Data Access "
                "(Accessibility on older macOS versions)."
            )

    def _key(self, key, down, flags):
        event = self.key_event(None, key, down)
        if not event:
            raise RabbitError("platform_error", "Cannot create keyboard event")
        self.event_flags(event, flags)
        return event

    def _tap(self, key, flags=0):
        own_modifier = {0x38: 1 << 17, 0x3C: 1 << 17, 0x3B: 1 << 18, 0x3E: 1 << 18,
                        0x3A: 1 << 19, 0x3D: 1 << 19, 0x37: 1 << 20, 0x36: 1 << 20}.get(key, 0)
        with self._owned(self._key(key, True, flags | own_modifier)) as down:
            with self._owned(self._key(key, False, flags & ~own_modifier)) as up:
                self.event_post(0, down)
                self.event_post(0, up)

    def _resolve_key(self, chord):
        if chord.key.lower() in NAMED_KEYS:
            return NAMED_KEYS[chord.key.lower()], 0
        if len(chord.key) != 1:
            raise RabbitError("unsupported", "Unknown physical key; use input() for Unicode text")
        character = chord.key
        if (chord.control or chord.alt or chord.meta) and "A" <= character <= "Z":
            character = character.lower()
        encoded = character.encode("utf-16-le")
        expected = [int.from_bytes(encoded[offset:offset + 2], "little") for offset in range(0, len(encoded), 2)]
        with self._owned(self.layout_source()) as source:
            if not source:
                raise RabbitError("unsupported", "Cannot read the active keyboard layout")
            data = self.layout_property(source, self.layout_key)
            if not data:
                raise RabbitError("unsupported", "The active input method does not expose a keyboard layout; use input()")
            layout = self.data_bytes(data)
            for combination in range(4):
                modifiers = (2 if combination & 1 else 0) | (8 if combination & 2 else 0)
                for key in range(128):
                    dead, length = ctypes.c_uint32(), ctypes.c_uint32()
                    result = (ctypes.c_uint16 * 8)()
                    status = self.translate_key(layout, key, 0, modifiers, self.keyboard_type(), 1,
                                                ctypes.byref(dead), 8, ctypes.byref(length), result)
                    if status == 0 and list(result[:length.value]) == expected:
                        return key, (1 << 17 if combination & 1 else 0) | (1 << 19 if combination & 2 else 0)
        raise RabbitError("unsupported", "The active keyboard layout cannot produce this key; use input()")

    def press(self, chord):
        key, flags = self._resolve_key(chord)
        self._require_input()
        for active, flag in ((chord.shift, 1 << 17), (chord.control, 1 << 18), (chord.alt, 1 << 19), (chord.meta, 1 << 20)):
            if active:
                flags |= flag
        releases = []
        active_flags = 0
        try:
            for modifier, flag in ((0x3B, 1 << 18), (0x3A, 1 << 19), (0x38, 1 << 17), (0x37, 1 << 20)):
                if flags & flag and modifier != key:
                    active_flags |= flag
                    with self._owned(self._key(modifier, True, active_flags)) as down:
                        up = self._key(modifier, False, active_flags & ~flag)
                        releases.append(up)
                        self.event_post(0, down)
            self._tap(key, flags)
        finally:
            for event in reversed(releases):
                self.event_post(0, event)
                self.release(event)

    def input(self, value):
        self._require_input()
        encoded = value.encode("utf-16-le")
        units = (ctypes.c_uint16 * (len(encoded) // 2)).from_buffer_copy(encoded)
        with self._owned(self._key(0, True, 0)) as down:
            with self._owned(self._key(0, False, 0)) as up:
                self.event_text(down, len(units), units)
                self.event_text(up, len(units), units)
                self.event_post(0, down)
                self.event_post(0, up)

    def press_native(self, code):
        self._require_input()
        self._tap(code)

    def move(self, x, y):
        self._require_input()
        with self._owned(self.mouse_event(None, 5, Point(x, y), 0)) as event:
            if not event:
                raise RabbitError("platform_error", "Cannot create pointer event")
            self.event_post(0, event)

    def position(self):
        with self._owned(self.event_create(None)) as event:
            if not event:
                raise RabbitError("platform_error", "Cannot read pointer position")
            point = self.event_position(event)
        display = self.screen()
        if not (0 <= point.x < display.width and 0 <= point.y < display.height):
            raise RabbitError("unsupported", "Pointer is outside the primary display")
        return point.x, point.y

    def click(self, button, count):
        self._require_input()
        point = Point(*self.position())
        down_type, up_type, native_button = {"left": (1, 2, 0), "right": (3, 4, 1), "middle": (25, 26, 2)}[button]
        for index in range(1, count + 1):
            with self._owned(self.mouse_event(None, down_type, point, native_button)) as down:
                with self._owned(self.mouse_event(None, up_type, point, native_button)) as up:
                    if not down or not up:
                        raise RabbitError("platform_error", "Cannot create click events")
                    for event in (down, up):
                        self.event_field(event, 1, index)
                        self.event_post(0, event)
            if index < count:
                time.sleep(0.05)

    def scroll(self, horizontal, vertical):
        self._require_input()
        with self._owned(self.scroll_event(None, 0, 2, round(vertical * 40), round(-horizontal * 40), 0)) as event:
            if not event:
                raise RabbitError("platform_error", "Cannot create scroll event")
            self.event_post(0, event)

    def capture(self):
        if self.capture_display is None:
            raise RabbitError("unsupported", "This macOS release does not provide synchronous CoreGraphics capture")
        with self._owned(self.capture_display(self.main_display())) as image:
            if not image:
                raise RabbitError("platform_error", "CoreGraphics capture returned no image; the API may be unavailable on this OS")
            width, height = self.image_width(image), self.image_height(image)
            if not width or not height or width * height > 134217728:
                raise RabbitError("unsupported", "Display is too large to capture")
            pixels = ctypes.create_string_buffer(width * height * 4)
            with self._owned(self.color_space(self.srgb)) as space:
                with self._owned(self.bitmap_context(pixels, width, height, 8, width * 4, space, 0x4001)) as context:
                    if not context:
                        raise RabbitError("platform_error", "Cannot convert captured pixels")
                    self.draw_image(context, Rect(Point(0, 0), Size(width, height)), image)
            return Frame(width, height, pixels.raw)

    def _attribute(self, element, name):
        with self._string(name) as key:
            value = ctypes.c_void_p()
            status = self.ax_attribute(element, key, ctypes.byref(value))
        if status == 0:
            return value.value
        if value.value:
            self.release(value.value)
        if status in (-25205, -25212):
            return None
        code = "permission_denied" if status == -25211 else "timeout" if status == -25204 else "stale_window"
        raise RabbitError(code, f"Cannot read {name} (AXError {status})")

    def _iter_windows(self, bundle_id=""):
        deadline = time.monotonic() + 5
        seen = set()
        with self._owned(self.window_info(0, 0)) as info:
            if not info:
                raise RabbitError("platform_error", "Cannot enumerate desktop windows")
            for index in range(self.array_count(info)):
                if time.monotonic() >= deadline:
                    raise RabbitError("timeout", "Window enumeration exceeded five seconds")
                owner = self.dictionary_value(self.array_at(info, index), self.window_pid_key)
                process = ctypes.c_int32()
                if not owner or not self.number_value(owner, 3, ctypes.byref(process)) or process.value in seen or process.value <= 0:
                    continue
                seen.add(process.value)
                identifier = self._bundle_id(process.value)
                if bundle_id and identifier != bundle_id:
                    continue
                with self._owned(self.ax_application(process.value)) as application:
                    if not application:
                        continue
                    self.ax_timeout(application, 0.25)
                    try:
                        windows = self._attribute(application, "AXWindows")
                    except RabbitError as error:
                        if error.code in ("timeout", "stale_window"):
                            continue
                        raise
                    with self._owned(windows):
                        if not windows or self.type_id(windows) != self.array_type():
                            continue
                        for position in range(self.array_count(windows)):
                            if time.monotonic() >= deadline:
                                raise RabbitError("timeout", "Window enumeration exceeded five seconds")
                            window = self.array_at(windows, position)
                            if not window:
                                continue
                            self.ax_timeout(window, 0.25)
                            yield window, process.value, identifier

    def _string_value(self, value):
        if not value or self.type_id(value) != self.string_type():
            return ""
        capacity = self.string_capacity(self.string_length(value), 0x08000100) + 1
        if capacity <= 0 or capacity > 16 * 1024 * 1024:
            raise RabbitError("platform_error", "Native string is too large")
        buffer = ctypes.create_string_buffer(capacity)
        if not self.string_copy(value, buffer, capacity, 0x08000100):
            raise RabbitError("platform_error", "Cannot decode the native string")
        return buffer.value.decode("utf-8")

    def _bundle_id(self, process):
        pool = self.pool_push()
        try:
            application = self.objc_message_pid(
                self.objc_class(b"NSRunningApplication"),
                self.objc_selector(b"runningApplicationWithProcessIdentifier:"),
                process,
            )
            if not application:
                return None
            identifier = self.objc_message(application, self.objc_selector(b"bundleIdentifier"))
            return self._string_value(identifier) or None
        finally:
            self.pool_pop(pool)

    def _window_title(self, window):
        try:
            title = self._attribute(window, "AXTitle")
        except RabbitError as error:
            if error.code in ("timeout", "stale_window"):
                return ""
            raise
        with self._owned(title):
            return self._string_value(title)

    def list_windows(self):
        result = []
        with closing(self._iter_windows()) as windows:
            for window, process, identifier in windows:
                title = self._window_title(window)
                self.ax_timeout(window, 5.0)
                result.append({"window": Window(self.retain(window), self.release), "title": title, "pid": process, "bundle_id": identifier})
        return result

    def find_window(self, title, class_name, bundle_id=""):
        if class_name:
            raise RabbitError("unsupported", "Window class selectors are Windows-specific")
        with closing(self._iter_windows(bundle_id)) as windows:
            for window, process, identifier in windows:
                if not title or self._window_title(window) == title:
                    self.ax_timeout(window, 5.0)
                    return Window(self.retain(window), self.release)
        return None

    def _frontmost_pid(self):
        pool = self.pool_push()
        try:
            workspace = self.objc_message(self.objc_class(b"NSWorkspace"), self.objc_selector(b"sharedWorkspace"))
            if not workspace:
                raise RabbitError("platform_error", "Cannot access NSWorkspace")
            application = self.objc_message(workspace, self.objc_selector(b"frontmostApplication"))
            if not application:
                return 0
            return self.objc_pid(application, self.objc_selector(b"processIdentifier"))
        finally:
            self.pool_pop(pool)

    def focused_window(self):
        process = self._frontmost_pid()
        if process <= 0:
            return None
        with self._owned(self.ax_application(process)) as application:
            if not application:
                raise RabbitError("platform_error", "Cannot create the application's Accessibility reference")
            self.ax_timeout(application, 5.0)
            window = self._attribute(application, "AXFocusedWindow")
            if window:
                self.ax_timeout(window, 5.0)
                return Window(window, self.release)
        return None

    def window_rect(self, window):
        with self._owned(self._attribute(window.pointer, "AXPosition")) as position:
            with self._owned(self._attribute(window.pointer, "AXSize")) as size:
                if not position or not size or self.type_id(position) != self.ax_value_type() or self.type_id(size) != self.ax_value_type():
                    raise RabbitError("stale_window", "Window geometry is unavailable")
                origin, extent = Point(), Size()
                if not self.ax_value(position, 1, ctypes.byref(origin)) or not self.ax_value(size, 2, ctypes.byref(extent)):
                    raise RabbitError("stale_window", "Invalid window geometry")
        display = self.screen()
        if not (0 <= origin.x < display.width and 0 <= origin.y < display.height):
            raise RabbitError("unsupported", "Window is outside the primary display")
        return origin.x, origin.y, extent.width, extent.height

    def cursor_id(self):
        raise RabbitError("unsupported", "Cursor resource identifiers are Windows-specific")

    def cursor_hash(self):
        pool = self.pool_push()
        try:
            cursor_class = self.objc_class(b"NSCursor")
            selector = self.objc_selector(b"currentSystemCursor")
            if not cursor_class or not self.objc_responds(
                cursor_class, self.objc_selector(b"respondsToSelector:"), selector
            ):
                raise RabbitError("unsupported", "NSCursor.currentSystemCursor is unavailable")
            cursor = self.objc_message(cursor_class, selector)
            if not cursor:
                raise RabbitError("unsupported", "The system cursor image is unavailable")
            source = self.objc_message(cursor, self.objc_selector(b"image"))
            if not source:
                raise RabbitError("unsupported", "The system cursor has no image")
            hotspot = self.objc_point(cursor, self.objc_selector(b"hotSpot"))
            if not math.isfinite(hotspot.x) or not math.isfinite(hotspot.y):
                raise RabbitError("platform_error", "The system cursor has an invalid hotspot")
            image = self.objc_image(
                source, self.objc_selector(b"CGImageForProposedRect:context:hints:"), None, None, None
            )
            if not image:
                raise RabbitError("unsupported", "Cannot obtain the system cursor pixels")
            width, height = self.image_width(image), self.image_height(image)
            if not (0 < width <= 4096 and 0 < height <= 4096):
                raise RabbitError("unsupported", "Invalid or oversized cursor image")
            pixels = ctypes.create_string_buffer(width * height * 4)
            with self._owned(self.color_space(self.srgb)) as space:
                if not space:
                    raise RabbitError("platform_error", "Cannot create the cursor color space")
                with self._owned(self.bitmap_context(pixels, width, height, 8, width * 4, space, 0x4001)) as context:
                    if not context:
                        raise RabbitError("platform_error", "Cannot convert cursor pixels")
                    self.draw_image(context, Rect(Point(0, 0), Size(width, height)), image)
            header = struct.pack("<IIdd", width, height, hotspot.x or 0.0, hotspot.y or 0.0)
            return zlib.crc32(pixels.raw, zlib.crc32(header))
        finally:
            self.pool_pop(pool)