import asyncio
from contextlib import asynccontextmanager
import importlib
import sys
import threading

from ._contracts import Frame, RabbitError, Screen, integer, key_chord, number, text
from ._errors import WarningLog, operational_error, recover, recover_sync
from . import _images


class Rabbit:
    def __init__(self, backend=None, platform: str = sys.platform):
        self.platform = platform
        self._backend = backend
        self._lock = asyncio.Lock()
        self._changed = asyncio.Event()
        self._loop = None
        self._pending = 0
        self._paused = False
        self._cancelled = False
        self._mode = "normalized"
        self._windows = {}
        self._next_window = 1
        self._awake_request = None
        self._awake_display = None
        self._awake_generation = 0
        self._awake_lock = threading.RLock()
        self._warnings = WarningLog()

    def _platform(self):
        if self._backend is None:
            if self.platform not in ("win32", "darwin"):
                raise RabbitError("unsupported", "Rabbit supports Windows and macOS")
            module = importlib.import_module(f".backends.{self.platform}", __package__)
            self._backend = module.Backend()
        return self._backend

    def _notify(self):
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._changed.set)
        else:
            self._changed.set()

    def pause(self) -> None:
        self._paused = True
        self._notify()

    def resume(self) -> None:
        self._paused = False
        self._notify()

    def cancel(self) -> None:
        self._cancelled = True
        try:
            self._release_keep_awake()
        finally:
            self._notify()

    def reset(self) -> None:
        if self._pending:
            raise RabbitError("invalid_argument", "Cancel and await active operations before resetting")
        self._release_keep_awake()
        self._windows.clear()
        self._mode = "normalized"
        self._paused = self._cancelled = False
        self._lock = asyncio.Lock()
        self._changed = asyncio.Event()
        self._loop = None

    def coordinate_mode(self, mode=None) -> str:
        if mode is not None:
            mode = text(mode, "mode")
            if mode not in ("normalized", "native"):
                raise RabbitError("invalid_argument", "Coordinate mode must be normalized or native")
            if self._pending:
                raise RabbitError("invalid_argument", "Cannot change coordinates during an operation")
            self._mode = mode
        return self._mode

    def capability(self, name: str) -> bool:
        name = text(name, "capability")
        supported = {"input", "capture", "windows", "normalized_dpi", "native_dpi", "cancellation"}
        if self.platform == "win32":
            supported.update(("vkey", "cursor_id", "cursor_hash"))
        if self.platform == "darwin":
            supported.add("cursor_hash")
        return self.platform in ("win32", "darwin") and name in supported

    @recover_sync()
    def log(self, message: str) -> None:
        print(text(message), flush=True)

    async def _checkpoint(self) -> None:
        while self._paused and not self._cancelled:
            self._changed.clear()
            if self._paused and not self._cancelled:
                await self._changed.wait()
        if self._cancelled:
            raise RabbitError("cancelled", "Execution cancelled; reset the idle context before another run")

    @asynccontextmanager
    async def _operation(self):
        self._pending += 1
        try:
            async with self._lock:
                self._loop = asyncio.get_running_loop()
                await self._checkpoint()
                yield
        finally:
            self._pending -= 1

    async def _thread(self, function, *arguments):
        task = asyncio.create_task(asyncio.to_thread(function, *arguments))
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                self.cancel()
            finally:
                # A cleanup failure must not abandon in-flight native work.
                while not task.done():
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if task.done() and not task.cancelled():
                    task.exception()
            raise
        await self._checkpoint()
        return result

    async def _native(self, method, *arguments):
        await self._checkpoint()
        return await self._thread(getattr(self._platform(), method), *arguments)

    def _release_resource(self, resource, operation):
        try:
            resource.release()
        except Exception as error:
            failure = operational_error(error)
            if failure is None:
                raise
            self._warnings.warn(operation, failure)
            return False
        return True

    def _release_keep_awake(self):
        # This path must bypass the operation queue and pause/cancel checkpoints.
        with self._awake_lock:
            self._awake_generation += 1
            if self._awake_request is not None:
                self._awake_display = None
                if not self._release_resource(self._awake_request, "keep_awake"):
                    return
                self._awake_request = None
                self._awake_display = None

    def _enable_keep_awake(self, display, generation):
        with self._awake_lock:
            if generation != self._awake_generation or self._cancelled:
                return
            if self._awake_request is not None and self._awake_display == display:
                return
        request = self._platform().keep_awake(display)
        try:
            with self._awake_lock:
                # Disable/cancel may have happened while the OS was acquiring it.
                if generation != self._awake_generation or self._cancelled:
                    return
                if self._awake_request is not None:
                    self._awake_display = None
                    self._awake_request.release()
                self._awake_request, self._awake_display = request, display
                request = None
        finally:
            if request is not None:
                # Cleanup must not replace the error that aborted installation.
                self._release_resource(request, "keep_awake")

    @recover()
    async def keep_awake(self, enabled: bool = True, *, display: bool = True) -> None:
        """Prevent idle system sleep, and optionally display sleep, until disabled."""
        if type(enabled) is not bool or type(display) is not bool:
            raise RabbitError("invalid_argument", "enabled and display must be booleans")
        if not enabled:
            self._release_keep_awake()
            return
        if self.platform not in ("win32", "darwin"):
            raise RabbitError("unsupported", "Keeping awake requires Windows or macOS")
        with self._awake_lock:
            generation = self._awake_generation
        try:
            async with self._operation():
                await self._thread(self._enable_keep_awake, display, generation)
        except asyncio.CancelledError:
            self.cancel()
            raise

    @recover()
    async def sleep(self, milliseconds: int) -> None:
        remaining = integer(milliseconds, "milliseconds", 0, 86400000) / 1000
        async with self._operation():
            while remaining > 0:
                await self._checkpoint()
                self._changed.clear()
                started = asyncio.get_running_loop().time()
                try:
                    await asyncio.wait_for(self._changed.wait(), remaining)
                except asyncio.TimeoutError:
                    pass
                remaining = max(0, remaining - (asyncio.get_running_loop().time() - started))
            await self._checkpoint()

    @recover()
    async def press(self, key: str) -> None:
        chord = key_chord(key, self.platform)
        async with self._operation():
            await self._native("press", chord)

    @recover()
    async def input(self, value: str) -> None:
        value = text(value)
        async with self._operation():
            for character in value:
                await self._checkpoint()
                await self._native("input", character)

    @recover()
    async def keyboard_press_native(self, code: int) -> None:
        code = integer(code, "keycode", 1 if self.platform == "win32" else 0, 254 if self.platform == "win32" else 127)
        async with self._operation():
            await self._native("press_native", code)

    @recover()
    async def keyboard_press_vkey(self, code: int) -> None:
        if self.platform != "win32":
            raise RabbitError("unsupported", "Windows virtual keys are not macOS keycodes")
        await self.keyboard_press_native(code)

    async def _screen(self) -> Screen:
        display = await self._native("screen")
        if min(display.width, display.height, display.pixel_width, display.pixel_height) <= 0:
            raise RabbitError("platform_error", "Invalid display dimensions")
        return display

    @recover()
    async def screen(self) -> tuple[int, int, int, int] | None:
        async with self._operation():
            display = await self._screen()
            return display.width, display.height, display.pixel_width, display.pixel_height

    @recover()
    async def dimensions(self) -> tuple[int, int] | None:
        async with self._operation():
            display = await self._screen()
            return (display.pixel_width, display.pixel_height) if self._mode == "native" else (display.width, display.height)

    @recover(lambda: (False, False, False))
    async def permissions(self) -> tuple[bool, bool, bool]:
        async with self._operation():
            return await self._native("permissions")

    @recover()
    async def moveto(self, x: float, y: float) -> None:
        x, y = number(x, "x", -32768, 32768), number(y, "y", -32768, 32768)
        async with self._operation():
            display = await self._screen()
            if self._mode == "native":
                x *= display.width / display.pixel_width
                y *= display.height / display.pixel_height
            if not (0 <= x < display.width and 0 <= y < display.height):
                raise RabbitError("unsupported", "This version supports the primary display only")
            await self._native("move", x, y)

    @recover()
    async def position(self) -> tuple[float, float] | None:
        async with self._operation():
            x, y = await self._native("position")
            display = await self._screen()
            if self._mode == "native":
                x *= display.pixel_width / display.width
                y *= display.pixel_height / display.height
            return x, y

    async def _click(self, button: str, count: int) -> None:
        button = text(button, "button")
        if button not in ("left", "right", "middle"):
            raise RabbitError("invalid_argument", "Mouse button must be left, right, or middle")
        async with self._operation():
            await self._native("click", button, count)

    @recover()
    async def click(self, button: str = "left") -> None:
        await self._click(button, 1)

    @recover()
    async def doubleclick(self) -> None:
        await self._click("left", 2)

    @recover()
    async def rightclick(self) -> None:
        await self._click("right", 1)

    @recover()
    async def scroll(self, vertical: float, horizontal: float = 0) -> None:
        vertical = number(vertical, "vertical", -10000, 10000)
        horizontal = number(horizontal, "horizontal", -10000, 10000)
        async with self._operation():
            await self._native("scroll", horizontal, vertical)

    async def _capture(self) -> Frame:
        frame = await self._native("capture")
        display = await self._screen()
        width, height = (display.pixel_width, display.pixel_height) if self._mode == "native" else (display.width, display.height)
        return await self._thread(_images.normalize, frame, width, height)

    @recover()
    async def screenshot(self) -> tuple[int, int, bytes] | None:
        async with self._operation():
            frame = await self._capture()
            return frame.width, frame.height, frame.rgba

    @recover(lambda: (-1, -1))
    async def findcolor(self, color: int, x: int, y: int, width: int, height: int, tolerance: float, adaptive: bool = False) -> tuple[int, int]:
        color = integer(color, "color", 0, 0xffffff)
        x, y = integer(x, "x", 0, 32767), integer(y, "y", 0, 32767)
        width, height = integer(width, "width", 1, 32768), integer(height, "height", 1, 32768)
        tolerance = number(tolerance, "tolerance", 0, 1)
        if type(adaptive) is not bool:
            raise RabbitError("invalid_argument", "adaptive must be a boolean")
        if adaptive and color == 0:
            raise RabbitError("invalid_argument", "Adaptive matching requires a non-black reference color")
        async with self._operation():
            frame = await self._capture()
            return await self._thread(_images.find_color, frame, color, x, y, width, height, tolerance, adaptive)

    def _remember(self, window) -> int:
        if window is None:
            return 0
        if len(self._windows) >= 4096 or self._next_window >= 9007199254740991:
            raise RabbitError("invalid_argument", "Release unused window references")
        reference = self._next_window
        self._next_window += 1
        self._windows[reference] = window
        return reference

    @recover(list)
    async def window_list(self) -> list[dict[str, object]]:
        async with self._operation():
            windows = await self._native("list_windows")
            if len(self._windows) + len(windows) > 4096 or self._next_window + len(windows) > 9007199254740991:
                raise RabbitError("invalid_argument", "Release unused window references before listing more windows")
            result = []
            created = []
            try:
                for window in windows:
                    reference = self._remember(window["window"])
                    created.append(reference)
                    result.append({"id": reference, "title": window["title"], "pid": window["pid"], "bundle_id": window.get("bundle_id")})
            except Exception:
                for reference in created:
                    self._windows.pop(reference, None)
                raise
            return result

    @recover(lambda: 0)
    async def window_find(self, title: str = "", class_name: str = "", bundle_id: str = "") -> int:
        title, class_name = text(title, "title"), text(class_name, "class_name")
        bundle_id = text(bundle_id, "bundle_id")
        if not (title or class_name or bundle_id) or any("\0" in value for value in (title, class_name, bundle_id)):
            raise RabbitError("invalid_argument", "Provide at least one window selector without null characters")
        if bundle_id and self.platform != "darwin":
            raise RabbitError("unsupported", "Bundle ID selectors are macOS-specific")
        if class_name and self.platform != "win32":
            raise RabbitError("unsupported", "Window class selectors are Windows-specific")
        async with self._operation():
            return self._remember(await self._native("find_window", title, class_name, bundle_id))

    @recover(lambda: 0)
    async def window_focused(self) -> int:
        async with self._operation():
            return self._remember(await self._native("focused_window"))

    @recover()
    async def window_rect(self, reference: int) -> tuple[float, float, float, float] | None:
        reference = integer(reference, "reference", 1, 9007199254740991)
        async with self._operation():
            if reference not in self._windows:
                raise RabbitError("stale_window", "Unknown or released window reference")
            x, y, width, height = await self._native("window_rect", self._windows[reference])
            if self._mode == "native":
                display = await self._screen()
                x, width = x * display.pixel_width / display.width, width * display.pixel_width / display.width
                y, height = y * display.pixel_height / display.height, height * display.pixel_height / display.height
            return x, y, width, height

    @recover()
    async def window_release(self, reference: int) -> None:
        reference = integer(reference, "reference", 1, 9007199254740991)
        async with self._operation():
            if reference not in self._windows:
                raise RabbitError("stale_window", "Unknown or released window reference")
            del self._windows[reference]

    @recover(lambda: 0)
    async def mouse_get_cursor_id(self) -> int:
        async with self._operation():
            return await self._native("cursor_id") if self.platform == "win32" else 0

    @recover()
    async def mouse_get_cursor(self) -> int | None:
        if self.platform != "win32":
            raise RabbitError("unsupported", "Legacy cursor ID-or-hash lookup is Windows-specific")
        async with self._operation():
            identifier = await self._native("cursor_id")
            return identifier if identifier else await self._native("cursor_hash")

    @recover()
    async def mouse_get_cursor_hash(self) -> int | None:
        if self.platform not in ("win32", "darwin"):
            raise RabbitError("unsupported", "Cursor image hashes require Windows or macOS")
        async with self._operation():
            return await self._native("cursor_hash")

    @recover()
    async def system_hotkey(self, identifier, keycode, modifiers) -> None:
        raise RabbitError("unsupported", "Global hotkeys are not supported in this bot version")