import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import rabbit
from rabbit._contracts import Frame, Screen


class OperationalFailureTests(unittest.IsolatedAsyncioTestCase):
    def context(self, error, platform="win32"):
        names = (
            "keep_awake", "press", "input", "press_native", "screen", "permissions", "move",
            "position", "click", "scroll", "capture", "list_windows", "find_window",
            "focused_window", "window_rect", "cursor_id", "cursor_hash",
        )
        backend = SimpleNamespace(**{name: Mock(side_effect=error) for name in names})
        bot = rabbit.Rabbit(backend=backend, platform=platform)
        bot._warnings.warn = Mock()
        return bot, backend

    async def test_all_desktop_api_fallbacks_on_both_platforms(self):
        cases = (
            ("keep_awake", (), None), ("press", ("A",), None), ("input", ("abc",), None),
            ("keyboard_press_native", (65,), None), ("keyboard_press_vkey", (65,), None),
            ("screen", (), None), ("dimensions", (), None), ("permissions", (), (False, False, False)),
            ("moveto", (1, 1), None), ("position", (), None), ("click", (), None),
            ("doubleclick", (), None), ("rightclick", (), None), ("scroll", (1,), None),
            ("screenshot", (), None), ("findcolor", (0xff0000, 0, 0, 1, 1, 0), (-1, -1)),
            ("window_list", (), []), ("window_find", ("Document",), 0), ("window_focused", (), 0),
            ("window_rect", (1,), None), ("window_release", (2,), None),
            ("mouse_get_cursor_id", (), 0), ("mouse_get_cursor_hash", (), None),
            ("mouse_get_cursor", (), None), ("system_hotkey", (0, 0, 0), None),
        )
        for platform in ("win32", "darwin"):
            for name, args, expected in cases:
                with self.subTest(platform=platform, method=name):
                    bot, _ = self.context(rabbit.RabbitError("platform_error", "Native failure"), platform)
                    bot._windows[1] = object()
                    self.assertEqual(await getattr(bot, name)(*args), expected)
                    self.assertEqual(bot._pending, 0)
                    if name != "mouse_get_cursor_id" or platform == "win32":
                        bot._warnings.warn.assert_called_once()

    async def test_os_error_categories_warn_and_return_unavailable(self):
        errors = [rabbit.RabbitError(code, "Unavailable") for code in (
            "platform_error", "permission_denied", "unsupported", "stale_window", "timeout",
        )] + [OSError("Native capture failed")]
        for error in errors:
            with self.subTest(error=error):
                bot, _ = self.context(error)
                self.assertIsNone(await bot.mouse_get_cursor_hash())
                bot._warnings.warn.assert_called_once()

    async def test_cursor_failure_does_not_match_zero_or_block_next_poll(self):
        bot, backend = self.context(None)
        backend.cursor_hash.side_effect = [
            rabbit.RabbitError("platform_error", "DrawIconEx failed (WinError 6)"), 0, 2253111864,
        ]
        self.assertIsNone(await bot.mouse_get_cursor_hash())
        self.assertEqual(await bot.mouse_get_cursor_hash(), 0)
        self.assertEqual(await bot.mouse_get_cursor_hash(), 2253111864)
        self.assertIn("WinError 6", str(bot._warnings.warn.call_args.args[1]))
        backend.cursor_id.side_effect = None
        backend.cursor_id.return_value = 42
        self.assertEqual(await bot.mouse_get_cursor(), 42)
        self.assertEqual(backend.cursor_hash.call_count, 3)

    async def test_internal_failure_aborts_actions_without_retries_or_fake_data(self):
        bot, backend = self.context(rabbit.RabbitError("permission_denied", "Input denied"))
        await bot.input("abc")
        backend.input.assert_called_once_with("a")
        await bot.doubleclick()
        backend.click.assert_called_once_with("left", 2)

        bot.coordinate_mode("native")
        await bot.moveto(1, 1)
        backend.move.assert_not_called()
        backend.screen.side_effect = None
        backend.screen.return_value = Screen(0, 0, 0, 0)
        await bot.moveto(1, 1)
        backend.move.assert_not_called()
        self.assertIsNone(await bot.position())

        with patch("rabbit._controller._images.find_color") as find_color:
            self.assertEqual(await bot.findcolor(0, 0, 0, 1, 1, 0), (-1, -1))
        find_color.assert_not_called()
        self.assertIsNone(await bot.screenshot())

    async def test_invalid_capture_still_uses_the_public_fallback(self):
        bot, backend = self.context(None)
        backend.screen.return_value = Screen(1, 1, 1, 1)
        backend.capture.return_value = Frame(1, 1, b"")
        self.assertIsNone(await bot.screenshot())
        self.assertEqual(await bot.findcolor(0, 0, 0, 1, 1, 0), (-1, -1))

    async def test_empty_collection_fallback_is_fresh_each_time(self):
        bot, _ = self.context(rabbit.RabbitError("platform_error", "Cannot list windows"))
        first = await bot.window_list()
        first.append({"id": 123})
        self.assertEqual(await bot.window_list(), [])

    async def test_programming_validation_and_unknown_errors_are_not_hidden(self):
        for error in (TypeError("bad native call"), RuntimeError("bug"), AssertionError("broken invariant"),
                      rabbit.RabbitError("invalid_argument", "Bad input"), rabbit.RabbitError("unknown", "Unexpected")):
            with self.subTest(error=error):
                bot, _ = self.context(error)
                with self.assertRaises(type(error)) as raised:
                    await bot.mouse_get_cursor_hash()
                self.assertIs(raised.exception, error)
                bot._warnings.warn.assert_not_called()
        bot, backend = self.context(None)
        with self.assertRaisesRegex(rabbit.RabbitError, "invalid_argument"):
            await bot.click("invalid")
        with self.assertRaises(TypeError):
            await bot.press()
        backend.click.assert_not_called()
        backend.press.assert_not_called()

    async def test_cancellation_takes_precedence_over_a_native_failure(self):
        bot, backend = self.context(None)

        def fail():
            bot.cancel()
            raise rabbit.RabbitError("platform_error", "Native failure during stop")

        backend.cursor_hash.side_effect = fail
        with self.assertRaisesRegex(rabbit.RabbitError, "cancelled"):
            await bot.mouse_get_cursor_hash()
        bot._warnings.warn.assert_not_called()
        with self.assertRaisesRegex(rabbit.RabbitError, "cancelled"):
            await bot.system_hotkey(0, 0, 0)

    async def test_task_cancellation_is_not_converted_to_a_default(self):
        bot, _ = self.context(None)
        bot.pause()
        pending = asyncio.create_task(bot.mouse_get_cursor_hash())
        await asyncio.sleep(0)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(bot._pending, 0)
        bot._warnings.warn.assert_not_called()

    async def test_cleanup_precedes_the_warning_and_default(self):
        bot, backend = self.context(None)
        released = []

        def failure():
            try:
                raise rabbit.RabbitError("platform_error", "Drawing failed")
            finally:
                released.append(True)

        def warning(name, error):
            self.assertEqual(released, [True])
            self.assertEqual(bot._pending, 0)
            self.assertFalse(bot._lock.locked())

        backend.cursor_hash.side_effect = failure
        bot._warnings.warn.side_effect = warning
        self.assertIsNone(await bot.mouse_get_cursor_hash())

    async def test_cancel_reset_and_disable_survive_release_failure(self):
        bot, backend = self.context(None)
        resource = SimpleNamespace(release=Mock(side_effect=rabbit.RabbitError("platform_error", "Cannot release")))
        backend.keep_awake.return_value = resource
        await bot.keep_awake()
        bot.cancel()
        self.assertTrue(bot._cancelled)
        self.assertIs(bot._awake_request, resource)
        await bot.keep_awake(False)
        bot.reset()
        self.assertFalse(bot._cancelled)
        self.assertIs(bot._awake_request, resource)
        resource.release.side_effect = None
        await bot.keep_awake(False)
        self.assertIsNone(bot._awake_request)

    async def test_warnings_are_throttled_and_native_details_are_visible(self):
        bot = rabbit.Rabbit(backend=SimpleNamespace(cursor_hash=Mock(side_effect=[
            rabbit.RabbitError("platform_error", "DrawIconEx (WinError 6)"),
            rabbit.RabbitError("platform_error", "DrawIconEx (WinError 8)"),
            rabbit.RabbitError("platform_error", "DrawIconEx (WinError 6)"),
        ])), platform="win32")
        bot._warnings._clock = Mock(side_effect=[0, 1, 5])
        with self.assertLogs("rabbit", level="WARNING") as logged:
            for _ in range(3):
                self.assertIsNone(await bot.mouse_get_cursor_hash())
        self.assertEqual(len(logged.records), 2)
        self.assertTrue(all("mouse_get_cursor_hash" in line and "WinError 6" in line for line in logged.output))
        self.assertEqual(len(bot._warnings._times), 1)

    async def test_cleanup_failure_does_not_hide_an_original_programming_error(self):
        bot, backend = self.context(None)
        current = SimpleNamespace(release=Mock(side_effect=TypeError("Programming error")))
        candidate = SimpleNamespace(release=Mock(side_effect=rabbit.RabbitError("platform_error", "Cleanup failed")))
        backend.keep_awake.side_effect = [current, candidate]
        await bot.keep_awake()
        with self.assertRaisesRegex(TypeError, "Programming error"):
            await bot.keep_awake(display=False)
        candidate.release.assert_called_once_with()
        bot._warnings.warn.assert_called_once()
        self.assertIs(bot._awake_request, current)
        current.release.side_effect = None
        await bot.keep_awake(False)

    async def test_warning_output_failure_is_not_fatal(self):
        bot = rabbit.Rabbit(backend=SimpleNamespace(cursor_hash=Mock(side_effect=OSError("Unavailable"))), platform="win32")
        with patch("rabbit._errors.logging.getLogger") as logger:
            logger.return_value.warning.side_effect = OSError("Closed output stream")
            self.assertIsNone(await bot.mouse_get_cursor_hash())


if __name__ == "__main__":
    unittest.main()