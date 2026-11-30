import asyncio
import ctypes
from ctypes import wintypes
import sys
import threading

from rabbit._contracts import key_chord


ACTIONS = ("start", "pause", "stop")


def normalize_shortcut(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    chord = key_chord(value)
    if chord.key.lower() in ("shift", "ctrl", "control", "alt", "option", "meta", "cmd", "command", "win"):
        raise ValueError("Choose a key as well as modifiers")
    modifiers = [name for enabled, name in ((chord.control, "Ctrl"), (chord.alt, "Alt"),
                                           (chord.shift, "Shift"), (chord.meta, "Meta")) if enabled]
    key = "Space" if chord.key == " " else chord.key.upper() if len(chord.key) == 1 or chord.key.lower().startswith("f") else chord.key
    return "+".join([*modifiers, key])


def validate_hotkeys(values: dict) -> dict[str, str]:
    result = {}
    used = set()
    for action in ACTIONS:
        value = values.get(action, "")
        if not isinstance(value, str):
            raise ValueError("Hotkeys must be strings")
        shortcut = normalize_shortcut(value)
        if shortcut and shortcut.casefold() in used:
            raise ValueError("Each action needs a different hotkey")
        used.add(shortcut.casefold())
        result[action] = shortcut
    return result


class Hotkeys:
    def __init__(self, on_action):
        self.on_action = on_action
        self.active = False
        self.error = ""
        self._thread = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._lock = asyncio.Lock()
        self._closed = False

    async def configure(self, bindings: dict):
        bindings = validate_hotkeys(bindings)
        async with self._lock:
            if self._closed:
                return
            await asyncio.to_thread(self.stop)
            self.error = ""
            if not any(bindings.values()):
                return
            self._loop = asyncio.get_running_loop()
            self._stop = threading.Event()
            self._ready = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(bindings,), daemon=True)
            self._thread.start()
            if not await asyncio.to_thread(self._ready.wait, 5):
                self.error = "Global shortcut registration did not finish"
                self._stop.set()

    async def close(self):
        self._closed = True
        async with self._lock:
            await asyncio.to_thread(self.stop)

    async def suspend(self):
        async with self._lock:
            await asyncio.to_thread(self.stop)

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
            if self._thread.is_alive():
                raise RuntimeError("The previous global shortcut listener has not stopped")
        self._thread = None
        self.active = False

    def _emit(self, action):
        if not self._stop.is_set() and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self.on_action, action)

    def _run(self, bindings):
        try:
            if sys.platform == "win32":
                self._windows(bindings)
            elif sys.platform == "darwin":
                self._macos(bindings)
            else:
                raise RuntimeError("Global shortcuts are supported on Windows and macOS")
        except Exception as error:
            self.error = str(error)
        finally:
            self.active = False
            self._ready.set()

    def _windows(self, bindings):
        from rabbit.backends.win32 import NAMED_KEYS

        user = ctypes.WinDLL("user32", use_last_error=True)
        user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user.RegisterHotKey.restype = wintypes.BOOL
        user.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user.UnregisterHotKey.restype = wintypes.BOOL
        user.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user.PeekMessageW.restype = wintypes.BOOL
        user.VkKeyScanW.argtypes = [wintypes.WCHAR]
        user.VkKeyScanW.restype = ctypes.c_short
        registered = {}
        try:
            for index, action in enumerate(ACTIONS, 1):
                value = bindings[action]
                if not value:
                    continue
                chord = key_chord(value, "win32")
                code = NAMED_KEYS.get(chord.key.lower())
                extra = 0
                if code is None and len(chord.key) == 1:
                    mapping = user.VkKeyScanW(chord.key.lower())
                    if mapping != -1:
                        code, extra = mapping & 255, (mapping >> 8) & 7
                if code is None:
                    raise ValueError(f"Unsupported shortcut key: {chord.key}")
                modifiers = 0x4000
                if chord.alt or extra & 4:
                    modifiers |= 1
                if chord.control or extra & 2:
                    modifiers |= 2
                if chord.shift or extra & 1:
                    modifiers |= 4
                if chord.meta:
                    modifiers |= 8
                identifier = 0x5100 + index
                if not user.RegisterHotKey(None, identifier, modifiers, code):
                    raise RuntimeError(f"Cannot register {value}; another application may already use it")
                registered[identifier] = action
            self.active = True
            self._ready.set()
            message = wintypes.MSG()
            while not self._stop.wait(0.02):
                while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    if message.message == 0x0312 and message.wParam in registered:
                        self._emit(registered[message.wParam])
        finally:
            for identifier in registered:
                user.UnregisterHotKey(None, identifier)

    def _macos(self, bindings):
        from rabbit.backends.darwin import Backend, bind

        backend = Backend()
        pointer = ctypes.c_void_p
        callback_type = ctypes.CFUNCTYPE(pointer, pointer, ctypes.c_uint32, pointer, pointer)
        create_tap = bind(backend.cg, "CGEventTapCreate", pointer,
                          [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint64, callback_type, pointer])
        enable_tap = bind(backend.cg, "CGEventTapEnable", None, [pointer, ctypes.c_bool])
        get_field = bind(backend.cg, "CGEventGetIntegerValueField", ctypes.c_int64, [pointer, ctypes.c_uint32])
        get_flags = bind(backend.cg, "CGEventGetFlags", ctypes.c_uint64, [pointer])
        create_source = bind(backend.cf, "CFMachPortCreateRunLoopSource", pointer, [pointer, pointer, ctypes.c_int64])
        invalidate = bind(backend.cf, "CFMachPortInvalidate", None, [pointer])
        current_loop = bind(backend.cf, "CFRunLoopGetCurrent", pointer, [])
        add_source = bind(backend.cf, "CFRunLoopAddSource", None, [pointer, pointer, pointer])
        remove_source = bind(backend.cf, "CFRunLoopRemoveSource", None, [pointer, pointer, pointer])
        run_loop = bind(backend.cf, "CFRunLoopRunInMode", ctypes.c_int32, [pointer, ctypes.c_double, ctypes.c_bool])
        common_mode = pointer.in_dll(backend.cf, "kCFRunLoopCommonModes")
        default_mode = pointer.in_dll(backend.cf, "kCFRunLoopDefaultMode")
        mask = sum(1 << bit for bit in (17, 18, 19, 20))
        actions = {}
        for action, shortcut in bindings.items():
            if not shortcut:
                continue
            chord = key_chord(shortcut, "darwin")
            code, flags = backend._resolve_key(chord)
            for enabled, bit in ((chord.shift, 17), (chord.control, 18), (chord.alt, 19), (chord.meta, 20)):
                if enabled:
                    flags |= 1 << bit
            key = code, flags & mask
            if key in actions:
                raise ValueError("Two shortcuts resolve to the same physical key combination")
            actions[key] = action

        tap = None

        def handle(proxy, event_type, event, context):
            try:
                if event_type in (0xFFFFFFFE, 0xFFFFFFFF):
                    if tap:
                        enable_tap(tap, True)
                elif event_type == 10 and not get_field(event, 8):
                    action = actions.get((get_field(event, 9), get_flags(event) & mask))
                    if action:
                        self._emit(action)
            except Exception:
                pass
            return event

        callback = callback_type(handle)
        tap = create_tap(1, 0, 1, 1 << 10, callback, None)
        if not tap:
            raise RuntimeError("Global shortcuts are unavailable. Check Input Monitoring and Device Control permissions for this app.")
        source = create_source(None, tap, 0)
        if not source:
            invalidate(tap)
            backend.release(tap)
            raise RuntimeError("Cannot create the global shortcut event source")
        loop = current_loop()
        try:
            add_source(loop, source, common_mode)
            enable_tap(tap, True)
            self.active = True
            self._ready.set()
            while not self._stop.is_set():
                run_loop(default_mode, 0.1, True)
        finally:
            enable_tap(tap, False)
            remove_source(loop, source, common_mode)
            invalidate(tap)
            backend.release(source)
            backend.release(tap)