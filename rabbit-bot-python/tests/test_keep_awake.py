import asyncio
import ctypes
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

import rabbit
from rabbit.backends.darwin import Backend as MacBackend
from rabbit.backends.win32 import Backend as WinBackend, PowerReasonContext


class KeepAwakeTests(unittest.IsolatedAsyncioTestCase):
    def context(self, platform="win32"):
        requests = []

        def create(display):
            request = SimpleNamespace(display=display, release=Mock())
            requests.append(request)
            return request

        backend = SimpleNamespace(keep_awake=Mock(side_effect=create))
        return rabbit.Rabbit(backend=backend, platform=platform), backend, requests

    async def test_default_idempotency_mode_changes_and_disable_on_both_platforms(self):
        self.assertTrue(callable(rabbit.keep_awake))
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform):
                bot, backend, requests = self.context(platform)
                self.assertIsNone(await bot.keep_awake())
                await bot.keep_awake()
                backend.keep_awake.assert_called_once_with(True)
                self.assertEqual(bot._pending, 0)
                await bot.keep_awake(display=False)
                self.assertEqual(backend.keep_awake.call_args_list, [call(True), call(False)])
                requests[0].release.assert_called_once_with()
                requests[1].release.assert_not_called()
                await bot.keep_awake(False)
                await bot.keep_awake(False)
                requests[1].release.assert_called_once_with()

    async def test_disable_does_not_initialize_native_backend(self):
        bot = rabbit.Rabbit(platform="unsupported")
        await bot.keep_awake(False)
        bot.cancel()
        await bot.keep_awake(False)
        bot.reset()
        self.assertIsNone(bot._backend)
        with self.assertLogs("rabbit", level="WARNING"):
            self.assertIsNone(await bot.keep_awake())

    async def test_strict_boolean_validation_before_native_calls(self):
        bot, backend, _ = self.context()
        for value in (None, 0, 1, "true", []):
            with self.subTest(value=value):
                with self.assertRaisesRegex(rabbit.RabbitError, "invalid_argument"):
                    await bot.keep_awake(value)
                with self.assertRaisesRegex(rabbit.RabbitError, "invalid_argument"):
                    await bot.keep_awake(False, display=value)
        with self.assertRaises(TypeError):
            await bot.keep_awake(True, False)
        backend.keep_awake.assert_not_called()

    async def test_cancel_and_reset_release_only_this_context(self):
        bot, _, requests = self.context()
        other, _, others = self.context()
        await bot.keep_awake()
        await other.keep_awake()
        bot.cancel()
        requests[0].release.assert_called_once_with()
        others[0].release.assert_not_called()
        await bot.keep_awake(False)
        with self.assertRaisesRegex(rabbit.RabbitError, "cancelled"):
            await bot.keep_awake()
        bot.reset()
        await bot.keep_awake()
        bot.reset()
        requests[1].release.assert_called_once_with()
        other.reset()
        others[0].release.assert_called_once_with()

    async def test_disable_bypasses_a_paused_operation(self):
        bot, _, requests = self.context()
        await bot.keep_awake()
        bot.pause()
        pending = asyncio.create_task(bot.sleep(0))
        await asyncio.sleep(0)
        requests[0].release.assert_not_called()
        await asyncio.wait_for(bot.keep_awake(False), 2)
        requests[0].release.assert_called_once_with()
        self.assertFalse(pending.done())
        bot.resume()
        await asyncio.wait_for(pending, 2)

    async def test_disable_invalidates_an_enable_queued_while_paused(self):
        bot, backend, _ = self.context()
        bot.pause()
        pending = asyncio.create_task(bot.keep_awake())
        await asyncio.sleep(0)
        await bot.keep_awake(False)
        bot.resume()
        await asyncio.wait_for(pending, 2)
        backend.keep_awake.assert_not_called()

    async def test_inflight_acquisition_is_released_after_disable_or_cancellation(self):
        for action in ("disable", "cancel", "task_cancel"):
            with self.subTest(action=action):
                bot, backend, _ = self.context()
                started, finish = asyncio.Event(), threading.Event()
                request = SimpleNamespace(release=Mock())
                loop = asyncio.get_running_loop()

                def acquire(display):
                    loop.call_soon_threadsafe(started.set)
                    if not finish.wait(5):
                        raise RuntimeError("Mock acquisition timed out")
                    return request

                backend.keep_awake.side_effect = acquire
                pending = asyncio.create_task(bot.keep_awake())
                try:
                    await asyncio.wait_for(started.wait(), 2)
                    with self.assertRaisesRegex(rabbit.RabbitError, "invalid_argument"):
                        bot.reset()
                    if action == "disable":
                        await bot.keep_awake(False)
                    elif action == "cancel":
                        bot.cancel()
                    else:
                        pending.cancel()
                finally:
                    finish.set()
                if action == "disable":
                    await asyncio.wait_for(pending, 2)
                elif action == "cancel":
                    with self.assertRaisesRegex(rabbit.RabbitError, "cancelled"):
                        await asyncio.wait_for(pending, 2)
                else:
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(pending, 2)
                request.release.assert_called_once_with()
                self.assertIsNone(bot._awake_request)
                self.assertEqual(bot._pending, 0)

    async def test_request_is_releasable_during_post_acquisition_pause(self):
        bot, backend, requests = self.context()
        installed = asyncio.Event()
        original_checkpoint, create = bot._checkpoint, backend.keep_awake.side_effect

        async def checkpoint():
            if bot._awake_request is not None:
                installed.set()
            await original_checkpoint()

        def acquire(display):
            bot.pause()
            return create(display)

        bot._checkpoint = checkpoint
        backend.keep_awake.side_effect = acquire
        pending = asyncio.create_task(bot.keep_awake())
        await asyncio.wait_for(installed.wait(), 2)
        await asyncio.wait_for(bot.keep_awake(False), 2)
        requests[0].release.assert_called_once_with()
        bot.resume()
        await asyncio.wait_for(pending, 2)

    async def test_failed_update_preserves_existing_request_and_cleanup_can_retry(self):
        bot, backend, requests = self.context()
        await bot.keep_awake()
        backend.keep_awake.side_effect = rabbit.RabbitError("platform_error", "Acquisition failed")
        with self.assertLogs("rabbit", level="WARNING"):
            self.assertIsNone(await bot.keep_awake(display=False))
        requests[0].release.assert_not_called()
        requests[0].release.side_effect = [rabbit.RabbitError("platform_error", "Release failed"), None]
        self.assertIsNone(await bot.keep_awake(False))
        self.assertIs(bot._awake_request, requests[0])
        await bot.keep_awake(False)
        self.assertIsNone(bot._awake_request)


class WindowsPowerTests(unittest.TestCase):
    def setUp(self):
        self.backend = WinBackend.__new__(WinBackend)

        def create(pointer):
            context = pointer._obj
            self.assertEqual((context.version, context.flags), (0, 1))
            self.assertEqual(context.reason.simple, "Rabbit desktop automation")
            return 101

        self.backend.kernel = SimpleNamespace(
            PowerCreateRequest=Mock(side_effect=create), PowerSetRequest=Mock(return_value=True),
            PowerClearRequest=Mock(return_value=True), CloseHandle=Mock(return_value=True),
        )

    def test_reason_layout_and_system_display_requests(self):
        self.assertEqual(PowerReasonContext.reason.offset, 8)
        self.assertEqual(ctypes.sizeof(PowerReasonContext), 32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)
        request = self.backend.keep_awake(True)
        self.assertEqual(self.backend.kernel.PowerSetRequest.call_args_list, [call(101, 1), call(101, 0)])
        request.release()
        request.release()
        self.assertEqual(self.backend.kernel.PowerClearRequest.call_args_list, [call(101, 0), call(101, 1)])
        self.backend.kernel.CloseHandle.assert_called_once_with(101)

    def test_system_only(self):
        request = self.backend.keep_awake(False)
        self.backend.kernel.PowerSetRequest.assert_called_once_with(101, 1)
        request.release()
        self.backend.kernel.PowerClearRequest.assert_called_once_with(101, 1)

    def test_failed_creation_does_not_use_invalid_handles(self):
        self.backend.kernel.PowerCreateRequest.side_effect = None
        for value in (None, ctypes.c_void_p(-1).value):
            self.backend.kernel.PowerCreateRequest.return_value = value
            with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
                self.backend.keep_awake(True)
        self.backend.kernel.PowerSetRequest.assert_not_called()
        self.backend.kernel.CloseHandle.assert_not_called()

    def test_partial_acquisition_is_rolled_back(self):
        self.backend.kernel.PowerSetRequest.side_effect = [True, False]
        with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
            self.backend.keep_awake(True)
        self.backend.kernel.PowerClearRequest.assert_called_once_with(101, 1)
        self.backend.kernel.CloseHandle.assert_called_once_with(101)

    def test_failed_close_can_retry_without_clearing_twice(self):
        request = self.backend.keep_awake(True)
        self.backend.kernel.CloseHandle.side_effect = [False, True]
        with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
            request.release()
        request.release()
        self.assertEqual(self.backend.kernel.PowerClearRequest.call_count, 2)
        self.assertEqual(self.backend.kernel.CloseHandle.call_count, 2)

    def test_close_still_happens_when_clear_fails(self):
        request = self.backend.keep_awake(True)
        self.backend.kernel.PowerClearRequest.return_value = False
        request.release()
        self.assertEqual(self.backend.kernel.PowerClearRequest.call_count, 2)
        self.backend.kernel.CloseHandle.assert_called_once_with(101)


class MacPowerTests(unittest.TestCase):
    def setUp(self):
        self.backend = MacBackend.__new__(MacBackend)
        self.strings, self.types, self.identifiers = {}, [], []
        self.next_string = 200

        def string_create(allocator, value, encoding):
            self.next_string += 1
            self.strings[self.next_string] = value.decode("utf-8")
            return self.next_string

        def create(kind, level, reason, output):
            self.assertEqual(level, 255)
            self.assertEqual(self.strings[reason], "Rabbit desktop automation")
            self.assertEqual(ctypes.sizeof(output._obj), 4)
            self.types.append(self.strings[kind])
            output._obj.value = 100 + len(self.types)
            self.identifiers.append(output._obj.value)
            return 0

        self.backend.string_create = Mock(side_effect=string_create)
        self.backend.release = Mock(side_effect=lambda pointer: self.strings.pop(pointer))
        self.backend.power_create = Mock(side_effect=create)
        self.backend.power_release = Mock(return_value=0)

    def test_system_and_display_assertions_and_string_lifetimes(self):
        request = self.backend.keep_awake(True)
        self.assertEqual(self.types, ["PreventUserIdleSystemSleep", "PreventUserIdleDisplaySleep"])
        self.assertEqual(self.strings, {})
        request.release()
        request.release()
        self.assertEqual(self.backend.power_release.call_args_list, [call(102), call(101)])

    def test_system_only(self):
        request = self.backend.keep_awake(False)
        self.assertEqual(self.types, ["PreventUserIdleSystemSleep"])
        request.release()
        self.backend.power_release.assert_called_once_with(101)

    def test_failed_second_assertion_releases_the_first_and_all_strings(self):
        original = self.backend.power_create.side_effect
        self.backend.power_create.side_effect = lambda *args: 1 if self.types else original(*args)
        with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
            self.backend.keep_awake(True)
        self.backend.power_release.assert_called_once_with(101)
        self.assertEqual(self.strings, {})

    def test_release_attempts_all_assertions_and_retains_failures_for_retry(self):
        request = self.backend.keep_awake(True)
        self.backend.power_release.side_effect = [1, 0, 0]
        with self.assertRaisesRegex(rabbit.RabbitError, "platform_error"):
            request.release()
        request.release()
        self.assertEqual(self.backend.power_release.call_args_list, [call(102), call(101), call(102)])


if __name__ == "__main__":
    unittest.main()