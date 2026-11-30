import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call
import zlib

import rabbit
from rabbit._contracts import Frame, Screen, key_chord
from rabbit.backends.darwin import Backend as MacBackend, Point
from rabbit.backends.win32 import Backend as WinBackend


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "bot_contract.json").read_text(encoding="utf-8"))


class FakeBackend:
    def __init__(self):
        self.pointer = (0, 0)
        self.typed = ""
        self.keys = []
        self.clicked = None
        self.bundle_id = None

    def screen(self):
        return Screen(*FIXTURE["screen"])

    def permissions(self):
        return True, True, True

    def press(self, chord):
        self.keys.append(chord)

    def input(self, value):
        self.typed += value

    def press_native(self, value):
        self.keys.append(value)

    def move(self, x, y):
        self.pointer = x, y

    def position(self):
        return self.pointer

    def click(self, button, count):
        self.clicked = button, count

    def scroll(self, horizontal, vertical):
        self.scrolled = horizontal, vertical

    def capture(self):
        width, height = FIXTURE["screen"][2:]
        rgba = bytearray([0, 0, 0, 255] * width * height)
        left, top, region_width, region_height = FIXTURE["color_region"]
        for row in range(top, top + region_height):
            for column in range(left, left + region_width):
                rgba[(row * width + column) * 4] = 255
        return Frame(width, height, bytes(rgba))

    def focused_window(self):
        return object()

    def list_windows(self):
        return [
            {"window": object(), "title": "Document", "pid": 123, "bundle_id": self.bundle_id},
            {"window": object(), "title": "Settings", "pid": 456, "bundle_id": self.bundle_id},
        ]

    def find_window(self, title, class_name, bundle_id=""):
        self.window_selector = title, class_name, bundle_id
        return None if title == "missing" else object()

    def window_rect(self, window):
        return tuple(FIXTURE["window_rect"])

    def cursor_id(self):
        return 42


class ContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.backend = FakeBackend()
        self.bot = rabbit.Rabbit(backend=self.backend, platform="win32")

    def error(self, code):
        return self.assertRaisesRegex(rabbit.RabbitError, code)

    async def test_keyboard_and_unicode(self):
        for key in FIXTURE["portable_keys"]:
            await self.bot.press(key)
        self.assertEqual(self.backend.keys[0].key, "F12")
        self.assertEqual(self.backend.keys[1].key, "}")
        self.assertTrue(self.backend.keys[2].control)
        self.assertEqual(self.backend.keys[3].key, "+")
        self.assertTrue(key_chord("Primary+A", "darwin").meta)
        await self.bot.input(FIXTURE["text"])
        self.assertEqual(self.backend.typed, FIXTURE["text"])
        for key in ("", "unknown+key", "constructor+key", "__proto__+key"):
            with self.error("invalid_argument"):
                await self.bot.press(key)
        with self.error("invalid_argument"):
            await self.bot.input("\ud800")

    async def test_validation(self):
        for value in (True, -1, 1.5, float("nan"), float("inf"), 2**100):
            with self.error("invalid_argument"):
                await self.bot.sleep(value)
        with self.assertRaises(TypeError):
            await self.bot.press()
        with self.error("invalid_argument"):
            self.bot.coordinate_mode("guess")
        with self.error("unsupported"):
            await self.bot.moveto(-1, 0)

    async def test_normalized_and_native_capture(self):
        width, height, rgba = await self.bot.screenshot()
        self.assertEqual((width, height, len(rgba)), (4, 4, 64))
        match = await self.bot.findcolor(FIXTURE["color"], 0, 0, 4, 4, 0)
        self.assertEqual(list(match), FIXTURE["normalized_match"])
        await self.bot.moveto(*match)
        self.assertEqual(self.backend.pointer, match)
        self.assertEqual(await self.bot.findcolor(0x00ff00, 0, 0, 4, 4, 0), (-1, -1))
        self.bot.coordinate_mode("native")
        width, height, rgba = await self.bot.screenshot()
        self.assertEqual((width, height, len(rgba)), (8, 8, 256))
        self.assertEqual(list(await self.bot.findcolor(FIXTURE["color"], 0, 0, 8, 8, 0)), FIXTURE["native_match"])
        await self.bot.moveto(6, 4)
        self.assertEqual(self.backend.pointer, (3, 2))
        self.assertEqual(await self.bot.position(), (6, 4))

    async def test_adaptive_color_matching_uses_one_capture_and_reference(self):
        self.backend.screen = lambda: Screen(5, 5, 5, 5)
        for sample in FIXTURE["lighting_samples"]:
            with self.subTest(sample=sample["name"]):
                pixels = bytearray([16, 32, 48, 255] * 25)
                pixels[48:51] = bytes(sample["rgb"])
                self.backend.capture = Mock(return_value=Frame(5, 5, bytes(pixels)))
                expected = (2, 2) if sample["match"] else (-1, -1)
                self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 5, 5, 0.3, adaptive=True), expected)
                self.backend.capture.assert_called_once_with()

    async def test_adaptive_color_mode_keeps_legacy_behavior_as_default(self):
        self.backend.screen = lambda: Screen(1, 1, 1, 1)
        self.backend.capture = Mock(return_value=Frame(1, 1, bytes([36, 8, 8, 255])))
        self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 1, 1, 0.3), (-1, -1))
        self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 1, 1, 0, adaptive=True), (0, 0))

    async def test_adaptive_color_combines_float_masks(self):
        self.backend.screen = lambda: Screen(3, 3, 3, 3)
        pixels = bytearray([200, 200, 200, 255] * 9)
        pixels[0:3] = bytes([144, 32, 32])
        pixels[16:19] = bytes([36, 8, 8])
        self.backend.capture = Mock(return_value=Frame(3, 3, bytes(pixels)))
        self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 3, 3, 0.3, adaptive=True), (1, 1))

        pixels[16:19] = bytes([18, 4, 4])
        self.backend.capture.return_value = Frame(3, 3, bytes(pixels))
        self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 3, 3, 0.3, adaptive=True), (0, 0))

    async def test_adaptive_color_matching_has_no_target_size_requirement(self):
        self.backend.screen = lambda: Screen(7, 7, 7, 7)
        for extent in (1, 3, 5):
            with self.subTest(extent=extent):
                pixels = bytearray([16, 32, 48, 255] * 49)
                start = 3 - extent // 2
                for row in range(start, start + extent):
                    for column in range(start, start + extent):
                        offset = (row * 7 + column) * 4
                        pixels[offset:offset + 3] = bytes([36, 8, 8])
                self.backend.capture = Mock(return_value=Frame(7, 7, bytes(pixels)))
                self.assertEqual(await self.bot.findcolor(0x902020, 0, 0, 7, 7, 0.3, adaptive=True), (3, 3))

    async def test_adaptive_color_statistics_are_limited_to_the_search_region(self):
        self.backend.screen = lambda: Screen(7, 7, 7, 7)
        pixels = bytearray([255, 255, 255, 255] * 49)
        for row in range(2, 5):
            for column in range(2, 5):
                offset = (row * 7 + column) * 4
                pixels[offset:offset + 3] = bytes([1, 2, 3])
        pixels[96:99] = bytes([18, 4, 4])
        self.backend.capture = Mock(return_value=Frame(7, 7, bytes(pixels)))
        self.assertEqual(await self.bot.findcolor(0x902020, 2, 2, 3, 3, 0.3, adaptive=True), (3, 3))

    async def test_adaptive_color_prefers_nearest_center_and_respects_bounds(self):
        self.backend.screen = lambda: Screen(7, 7, 7, 7)
        pixels = bytearray([16, 32, 48, 255] * 49)
        for row, column, color in ((0, 0, [144, 32, 32]), (1, 1, [144, 32, 32]), (4, 4, [36, 8, 8])):
            offset = (row * 7 + column) * 4
            pixels[offset:offset + 3] = bytes(color)
        self.backend.capture = Mock(return_value=Frame(7, 7, bytes(pixels)))
        self.assertEqual(await self.bot.findcolor(0x902020, 1, 1, 5, 5, 0.3, adaptive=True), (4, 4))
        self.assertEqual(await self.bot.findcolor(0x902020, 5, 5, 2, 2, 0.3, adaptive=True), (-1, -1))

    async def test_adaptive_color_validation_happens_before_capture(self):
        self.backend.capture = Mock()
        for adaptive in (None, 1, "true"):
            with self.error("invalid_argument"):
                await self.bot.findcolor(0x902020, 0, 0, 4, 4, 0.3, adaptive)
        with self.error("invalid_argument"):
            await self.bot.findcolor(0, 0, 0, 4, 4, 0.3, adaptive=True)
        self.backend.capture.assert_not_called()

    async def test_windows_and_reset(self):
        reference = await self.bot.window_focused()
        self.assertEqual(await self.bot.window_rect(reference), tuple(FIXTURE["window_rect"]))
        self.bot.coordinate_mode("native")
        self.assertEqual(await self.bot.window_rect(reference), (2, 2, 4, 4))
        await self.bot.window_release(reference)
        with self.error("stale_window"):
            await self.bot.window_rect(reference)
        reference = await self.bot.window_focused()
        self.bot.reset()
        self.assertEqual(self.bot.coordinate_mode(), "normalized")
        with self.error("stale_window"):
            await self.bot.window_rect(reference)
        self.assertEqual(await self.bot.window_find("missing"), 0)

    async def test_window_list_returns_usable_references(self):
        windows = await self.bot.window_list()
        self.assertEqual([(window["title"], window["pid"]) for window in windows], [("Document", 123), ("Settings", 456)])
        self.assertEqual(len({window["id"] for window in windows}), 2)
        self.assertTrue(all(window["bundle_id"] is None for window in windows))
        for window in windows:
            self.assertEqual(await self.bot.window_rect(window["id"]), tuple(FIXTURE["window_rect"]))
            await self.bot.window_release(window["id"])
        self.assertEqual(self.bot._windows, {})

    async def test_empty_window_list(self):
        self.backend.list_windows = lambda: []
        self.assertEqual(await self.bot.window_list(), [])

    async def test_bundle_selector_and_metadata(self):
        bot = rabbit.Rabbit(backend=self.backend, platform="darwin")
        self.backend.bundle_id = "com.example.Editor"
        windows = await bot.window_list()
        self.assertTrue(all(window["bundle_id"] == "com.example.Editor" for window in windows))
        self.assertGreater(await bot.window_find(bundle_id="com.example.Editor"), 0)
        self.assertEqual(self.backend.window_selector, ("", "", "com.example.Editor"))
        await bot.window_find("Document", bundle_id="com.example.Editor")
        self.assertEqual(self.backend.window_selector, ("Document", "", "com.example.Editor"))

    async def test_window_selector_validation(self):
        with self.error("invalid_argument"):
            await self.bot.window_find()
        with self.error("invalid_argument"):
            await self.bot.window_find("Document", bundle_id="invalid\0id")
        with self.error("unsupported"):
            await self.bot.window_find("Document", bundle_id="com.example.Editor")
        bot = rabbit.Rabbit(backend=self.backend, platform="darwin")
        with self.error("unsupported"):
            await bot.window_find("Document", class_name="EditorWindow")
        await self.bot.window_find(class_name="EditorWindow")
        self.assertEqual(self.backend.window_selector, ("", "EditorWindow", ""))

    async def test_window_list_limit_is_atomic(self):
        self.bot._windows = {reference: object() for reference in range(1, 4096)}
        with self.error("invalid_argument"):
            await self.bot.window_list()
        self.assertEqual(len(self.bot._windows), 4095)
        self.assertEqual(self.bot._next_window, 1)

    async def test_public_window_names(self):
        for name in ("window_list", "window_find", "window_focused", "window_rect", "window_release"):
            self.assertTrue(callable(getattr(rabbit, name)))

    async def test_clicks_and_capabilities(self):
        await self.bot.doubleclick()
        self.assertEqual(self.backend.clicked, ("left", 2))
        await self.bot.rightclick()
        self.assertEqual(self.backend.clicked, ("right", 1))
        for feature in FIXTURE["unsupported_capabilities"]:
            self.assertFalse(self.bot.capability(feature))
        with self.error("unsupported"):
            await self.bot.system_hotkey(0, 0, 0)
        with self.error("unsupported"):
            await self.bot.mouse_get_cursor_hash()

    async def test_pause_resume_and_cancel(self):
        self.bot.pause()
        pending = asyncio.create_task(self.bot.input("A"))
        await asyncio.sleep(0.01)
        self.assertFalse(pending.done())
        self.assertEqual(self.backend.typed, "")
        with self.error("invalid_argument"):
            self.bot.reset()
        self.bot.resume()
        await asyncio.wait_for(pending, 2)
        self.assertEqual(self.backend.typed, "A")
        pending = asyncio.create_task(self.bot.sleep(60000))
        await asyncio.sleep(0)
        self.bot.cancel()
        with self.error("cancelled"):
            await asyncio.wait_for(pending, 2)
        self.bot.reset()
        await self.bot.sleep(0)


    async def test_cursor_ids_alias_and_macos_hashes(self):
        self.backend.cursor_hash = Mock(return_value=0x89abcdef)
        self.assertTrue(self.bot.capability("cursor_id"))
        self.assertFalse(self.bot.capability("cursor_hash"))
        self.assertEqual(await self.bot.mouse_get_cursor_id(), 42)
        self.assertEqual(await self.bot.mouse_get_cursor(), 42)

        bot = rabbit.Rabbit(backend=self.backend, platform="darwin")
        self.assertFalse(bot.capability("cursor_id"))
        self.assertTrue(bot.capability("cursor_hash"))
        self.assertEqual(await bot.mouse_get_cursor_hash(), 0x89abcdef)
        bot.coordinate_mode("native")
        self.assertEqual(await bot.mouse_get_cursor_hash(), 0x89abcdef)
        for method in (bot.mouse_get_cursor_id, bot.mouse_get_cursor):
            with self.error("unsupported"):
                await method()

        bot.cancel()
        with self.error("cancelled"):
            await bot.mouse_get_cursor_hash()
        self.assertEqual(self.backend.cursor_hash.call_count, 2)


class MacCursorHashTests(unittest.TestCase):
    def setUp(self):
        self.pixels = bytes.fromhex("ff0000ff00800080")
        self.backend = MacBackend.__new__(MacBackend)
        self.backend.pool_push = Mock(return_value=101)
        self.backend.pool_pop = Mock()
        self.backend.objc_class = Mock(return_value=102)
        self.backend.objc_selector = lambda name: name
        self.backend.objc_responds = Mock(return_value=True)
        self.backend.objc_message = Mock(side_effect=lambda receiver, selector: {
            (102, b"currentSystemCursor"): 103, (103, b"image"): 104,
        }[receiver, selector])
        self.backend.objc_point = Mock(return_value=Point(1.25, 0.5))
        self.backend.objc_image = Mock(return_value=105)
        self.backend.image_width = Mock(return_value=2)
        self.backend.image_height = Mock(return_value=1)
        self.backend.srgb = 106
        self.backend.color_space = Mock(return_value=107)
        self.backend.release = Mock()

        def bitmap(pixels, *arguments):
            self.buffer = pixels
            return 108

        def draw(context, bounds, image):
            self.buffer.raw = self.pixels

        self.backend.bitmap_context = Mock(side_effect=bitmap)
        self.backend.draw_image = Mock(side_effect=draw)

    def test_hash_format_and_native_lifetimes(self):
        header = bytes.fromhex("02000000 01000000 000000000000f43f 000000000000e03f")
        self.assertEqual(self.backend.cursor_hash(), zlib.crc32(header + self.pixels))
        self.backend.objc_class.assert_called_once_with(b"NSCursor")
        self.backend.objc_responds.assert_called_once_with(102, b"respondsToSelector:", b"currentSystemCursor")
        self.backend.objc_image.assert_called_once_with(104, b"CGImageForProposedRect:context:hints:", None, None, None)
        self.assertEqual(self.backend.bitmap_context.call_args.args[1:], (2, 1, 8, 8, 107, 0x4001))
        self.assertEqual(self.backend.release.call_args_list, [call(108), call(107)])
        self.backend.pool_pop.assert_called_once_with(101)

    def test_hash_depends_on_pixels_and_hotspot_not_native_pointer(self):
        original = self.backend.cursor_hash()
        self.backend.objc_image.return_value = 205
        self.assertEqual(self.backend.cursor_hash(), original)
        self.pixels = bytes.fromhex("fe0000ff00800080")
        self.assertNotEqual(self.backend.cursor_hash(), original)
        self.pixels = bytes.fromhex("ff0000ff00800080")
        self.backend.objc_point.return_value = Point(1.5, 0.5)
        self.assertNotEqual(self.backend.cursor_hash(), original)

    def test_missing_api_or_cursor_is_explicitly_unsupported(self):
        for selector in (b"respondsToSelector:", b"currentSystemCursor", b"image", b"CGImageForProposedRect:context:hints:"):
            with self.subTest(selector=selector):
                self.setUp()
                if selector == b"respondsToSelector:":
                    self.backend.objc_responds.return_value = False
                elif selector == b"CGImageForProposedRect:context:hints:":
                    self.backend.objc_image.return_value = None
                else:
                    message = self.backend.objc_message.side_effect
                    self.backend.objc_message.side_effect = lambda receiver, name: None if name == selector else message(receiver, name)
                with self.assertRaisesRegex(rabbit.RabbitError, "unsupported"):
                    self.backend.cursor_hash()
                self.backend.bitmap_context.assert_not_called()
                self.backend.pool_pop.assert_called_once_with(101)

    def test_invalid_image_size_is_rejected_before_allocation(self):
        for width in (0, 4097):
            with self.subTest(width=width):
                self.backend.image_width.return_value = width
                with self.assertRaisesRegex(rabbit.RabbitError, "unsupported"):
                    self.backend.cursor_hash()
        self.backend.bitmap_context.assert_not_called()
        self.assertEqual(self.backend.pool_pop.call_count, 2)

    def test_conversion_failures_release_owned_objects(self):
        for failed_method, expected_releases in (("color_space", []), ("bitmap_context", [call(107)])):
            with self.subTest(failed_method=failed_method):
                self.setUp()
                setattr(self.backend, failed_method, Mock(return_value=None))
                with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
                    self.backend.cursor_hash()
                self.assertEqual(self.backend.release.call_args_list, expected_releases)
                self.backend.pool_pop.assert_called_once_with(101)

        self.setUp()
        self.backend.draw_image.side_effect = RuntimeError("drawing failed")
        with self.assertRaisesRegex(RuntimeError, "drawing failed"):
            self.backend.cursor_hash()
        self.assertEqual(self.backend.release.call_args_list, [call(108), call(107)])
        self.backend.pool_pop.assert_called_once_with(101)


class MacInputPermissionTests(unittest.TestCase):
    def test_denied_preflight_warns_once_and_attempts_input(self):
        backend = MacBackend.__new__(MacBackend)
        backend._input_warning_emitted = False
        backend.input_access = Mock(return_value=False)
        backend._tap = Mock()

        with self.assertLogs("rabbit.backends.darwin", level="WARNING") as messages:
            backend.press_native(12)
            backend.press_native(13)

        self.assertEqual(len(messages.records), 1)
        self.assertIn("attempting input anyway", messages.output[0])
        self.assertEqual(backend._tap.call_count, 2)
        backend._tap.assert_called_with(13)

    def test_granted_preflight_does_not_warn(self):
        backend = MacBackend.__new__(MacBackend)
        backend._input_warning_emitted = False
        backend.input_access = Mock(return_value=True)
        backend._tap = Mock()

        with self.assertNoLogs("rabbit.backends.darwin", level="WARNING"):
            backend.press_native(12)

        backend._tap.assert_called_once_with(12)


class MacCapturePermissionTests(unittest.TestCase):
    def setUp(self):
        self.backend = MacBackend.__new__(MacBackend)
        self.backend.input_access = Mock(return_value=False)
        self.backend.capture_access = Mock(return_value=False)
        self.backend.ax_access = Mock(return_value=False)
        self.backend.main_display = Mock(return_value=1)
        self.backend.capture_display = Mock(return_value=100)
        self.backend.image_width = Mock(return_value=2)
        self.backend.image_height = Mock(return_value=1)
        self.backend.srgb = 101
        self.backend.color_space = Mock(return_value=102)
        self.backend.bitmap_context = Mock(return_value=103)
        self.backend.draw_image = Mock()
        self.backend.release = Mock()

    def test_denied_preflight_does_not_block_capture(self):
        self.assertEqual(self.backend.permissions(), (False, False, False))
        frame = self.backend.capture()
        self.assertEqual((frame.width, frame.height, frame.rgba), (2, 1, bytes(8)))
        self.backend.capture_display.assert_called_once_with(1)
        self.backend.capture_access.assert_called_once_with()
        self.assertEqual(self.backend.release.call_args_list, [call(103), call(102), call(100)])

    def test_capture_failure_is_reported_after_the_native_attempt(self):
        self.backend.capture_display.return_value = None
        with self.assertRaisesRegex(rabbit.RabbitError, "platform_error: CoreGraphics capture returned no image"):
            self.backend.capture()
        self.backend.capture_display.assert_called_once_with(1)
        self.backend.capture_access.assert_not_called()
        self.backend.bitmap_context.assert_not_called()


class MacFocusedWindowTests(unittest.TestCase):
    def backend(self, process=123, window=200):
        backend = MacBackend.__new__(MacBackend)
        backend.ax_access = Mock(return_value=False)
        backend._frontmost_pid = Mock(return_value=process)
        backend.ax_application = Mock(return_value=100)
        backend.ax_timeout = Mock(return_value=0)
        backend._attribute = Mock(return_value=window)
        backend.release = Mock()
        return backend

    def test_queries_frontmost_application_directly(self):
        backend = self.backend()
        window = backend.focused_window()

        self.assertEqual(window.pointer, 200)
        backend.ax_application.assert_called_once_with(123)
        backend._attribute.assert_called_once_with(100, "AXFocusedWindow")
        backend.ax_access.assert_not_called()
        self.assertEqual(backend.ax_timeout.call_args_list[0].args, (100, 5.0))
        backend.release.assert_called_once_with(100)
        window._finalizer()
        backend.release.assert_called_with(200)

    def test_no_frontmost_application(self):
        backend = self.backend(process=0)

        self.assertIsNone(backend.focused_window())
        backend.ax_application.assert_not_called()
        backend._attribute.assert_not_called()

    def test_application_without_focused_window(self):
        backend = self.backend(window=None)

        self.assertIsNone(backend.focused_window())
        backend.release.assert_called_once_with(100)

    def test_native_permission_errors_are_not_suppressed(self):
        backend = self.backend()
        backend._attribute.side_effect = rabbit.RabbitError("permission_denied", "AX read denied")
        with self.assertRaisesRegex(rabbit.RabbitError, "permission_denied: AX read denied"):
            backend.focused_window()
        with self.assertRaisesRegex(rabbit.RabbitError, "permission_denied: AX read denied"):
            backend.window_rect(Mock(pointer=200))
        self.assertEqual(backend._attribute.call_args_list, [call(100, "AXFocusedWindow"), call(200, "AXPosition")])
        backend.ax_access.assert_not_called()


class WindowsEnumerationTests(unittest.TestCase):
    def backend(self):
        backend = WinBackend.__new__(WinBackend)
        backend._enum_callback = lambda callback: callback
        backend.user = Mock()
        titles = {1: "Document", 2: FIXTURE["text"]}
        backend._window = lambda handle: (handle, handle + 100) if handle in titles else None
        backend.user.GetWindowTextLengthW.side_effect = lambda handle: len(titles[handle].encode("utf-16-le")) // 2

        def copy_title(handle, buffer, capacity):
            buffer.value = titles[handle]
            return len(titles[handle].encode("utf-16-le")) // 2

        def enumerate_windows(callback, parameter):
            for handle in (1, 2, 3):
                if not callback(handle, parameter):
                    return False
            return True

        backend.user.GetWindowTextW.side_effect = copy_title
        backend.user.EnumWindows.side_effect = enumerate_windows
        return backend

    def test_titles_processes_and_disappearing_handles(self):
        windows = self.backend().list_windows()
        self.assertEqual([(window["title"], window["pid"]) for window in windows], [("Document", 101), (FIXTURE["text"], 102)])
        self.assertEqual([window["window"] for window in windows], [(1, 101), (2, 102)])

    def test_callback_errors_are_raised_after_enumeration(self):
        backend = self.backend()
        backend.user.GetWindowTextLengthW.side_effect = RuntimeError("Cannot read title")
        with self.assertRaisesRegex(RuntimeError, "Cannot read title"):
            backend.list_windows()


class MacWindowEnumerationTests(unittest.TestCase):
    def test_denied_preflight_does_not_block_or_reject_empty_enumeration(self):
        backend = MacBackend.__new__(MacBackend)
        backend.ax_access = Mock(return_value=False)
        backend.window_info = Mock(return_value=100)
        backend.array_count = Mock(return_value=0)
        backend.release = Mock()
        self.assertEqual(backend.list_windows(), [])
        self.assertIsNone(backend.find_window("missing", ""))
        self.assertEqual(backend.window_info.call_count, 2)
        self.assertEqual(backend.release.call_args_list, [call(100), call(100)])
        backend.ax_access.assert_not_called()

    def backend(self):
        backend = MacBackend.__new__(MacBackend)
        backend.closed = False

        def windows(bundle_id=""):
            try:
                for window in ((100, 123, "com.example.Editor"), (200, 456, None)):
                    if not bundle_id or window[2] == bundle_id:
                        yield window
            finally:
                backend.closed = True

        backend._iter_windows = windows
        backend._window_title = lambda window: "Document" if window == 100 else FIXTURE["text"]
        backend.retain = Mock(side_effect=lambda window: window)
        backend.release = Mock()
        backend.ax_timeout = Mock()
        return backend

    def test_listing_retains_only_returned_windows(self):
        backend = self.backend()
        windows = backend.list_windows()
        self.assertTrue(backend.closed)
        self.assertEqual([(window["title"], window["pid"]) for window in windows], [("Document", 123), (FIXTURE["text"], 456)])
        self.assertEqual([window["bundle_id"] for window in windows], ["com.example.Editor", None])
        self.assertEqual(backend.retain.call_count, 2)
        for window in windows:
            window["window"]._finalizer()
        self.assertEqual(backend.release.call_count, 2)

    def test_find_closes_enumeration_after_match(self):
        backend = self.backend()
        window = backend.find_window("Document", "")
        self.assertTrue(backend.closed)
        backend.retain.assert_called_once_with(100)
        self.assertEqual(window.pointer, 100)
        window._finalizer()

    def test_bundle_only_and_combined_lookup(self):
        backend = self.backend()
        window = backend.find_window("", "", "com.example.Editor")
        self.assertEqual(window.pointer, 100)
        window._finalizer()
        self.assertIsNone(backend.find_window("Document", "", "com.example.Other"))
        self.assertIsNone(backend.find_window("missing", "", "com.example.Editor"))

    def test_bundle_id_is_read_before_releasing_autorelease_pool(self):
        backend = MacBackend.__new__(MacBackend)
        backend.pool_push = Mock(return_value=99)
        backend.pool_pop = Mock()
        backend.objc_class = Mock(return_value=1)
        backend.objc_selector = Mock(side_effect=lambda name: name)
        backend.objc_message_pid = Mock(return_value=2)
        backend.objc_message = Mock(return_value=3)

        def read_string(value):
            backend.pool_pop.assert_not_called()
            self.assertEqual(value, 3)
            return "com.example.Editor"

        backend._string_value = read_string
        self.assertEqual(backend._bundle_id(123), "com.example.Editor")
        backend.objc_message_pid.assert_called_once_with(1, b"runningApplicationWithProcessIdentifier:", 123)
        backend.pool_pop.assert_called_once_with(99)

    def test_missing_running_application_has_no_bundle_id(self):
        backend = MacBackend.__new__(MacBackend)
        backend.pool_push = Mock(return_value=99)
        backend.pool_pop = Mock()
        backend.objc_class = Mock(return_value=1)
        backend.objc_selector = Mock(return_value=2)
        backend.objc_message_pid = Mock(return_value=None)
        self.assertIsNone(backend._bundle_id(123))
        backend.pool_pop.assert_called_once_with(99)


if __name__ == "__main__":
    unittest.main()