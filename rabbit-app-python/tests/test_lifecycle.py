import asyncio
from contextlib import ExitStack
from functools import partial
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from rabbit_app.controller import AppController
from rabbit_app.inspection import Inspection


class RedrawLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def state(self):
        from rabbit_app.ui.app import RabbitAppState

        controller = AppController(sounds=SimpleNamespace(play=Mock(), close=AsyncMock()))
        state = SimpleNamespace(
            controller=controller, alive=True, update_pending=False, _update_timer=None,
            widget=SimpleNamespace(hotkeys=SimpleNamespace(on_action=Mock())), setState=Mock(),
            editors={"script.py": SimpleNamespace(dispose=Mock())},
            find_field=SimpleNamespace(dispose=Mock()), replace_field=SimpleNamespace(dispose=Mock()),
            output_field=SimpleNamespace(dispose=Mock()), editor_focus=SimpleNamespace(dispose=Mock()),
        )
        state.changed = partial(RabbitAppState.changed, state)
        state.stop_updates = partial(RabbitAppState.stop_updates, state)
        controller.add_listener(state.changed)
        return RabbitAppState, state

    async def test_close_cancels_the_queued_redraw_before_save_notifications(self):
        _, state = self.state()
        timer = Mock()
        loop = SimpleNamespace(call_later=Mock(return_value=timer))
        with patch("rabbit_app.ui.app.asyncio.get_running_loop", return_value=loop):
            state.controller.notify()
            state.controller.notify()
        loop.call_later.assert_called_once()
        update = loop.call_later.call_args.args[1]
        self.assertTrue(state.update_pending)

        state.controller.begin_close()
        timer.cancel.assert_called_once_with()
        self.assertFalse(state.alive)
        self.assertFalse(state.update_pending)
        self.assertIsNone(state._update_timer)
        self.assertEqual(state.controller._listeners, set())
        state.controller.save_all()
        state.controller.notify()
        update()  # Even an already-dispatched callback must not touch the engine.
        state.setState.assert_not_called()
        state.widget.hotkeys.on_action("start")
        self.assertFalse(state.controller.runner.active)

    async def test_live_redraw_still_coalesces_changes_and_resets_the_timer(self):
        _, state = self.state()
        loop = SimpleNamespace(call_later=Mock(return_value=Mock()))
        with patch("rabbit_app.ui.app.asyncio.get_running_loop", return_value=loop):
            state.changed()
            state.changed()
            loop.call_later.assert_called_once()
            loop.call_later.call_args.args[1]()
            state.setState.assert_called_once()
            self.assertIsNone(state._update_timer)
            self.assertFalse(state.update_pending)
            state.changed()
        self.assertEqual(loop.call_later.call_count, 2)
        state.stop_updates()

    async def test_dispose_also_cancels_pending_callbacks(self):
        state_type, state = self.state()
        timer = Mock()
        loop = SimpleNamespace(call_later=Mock(return_value=timer))
        with patch("rabbit_app.ui.app.asyncio.get_running_loop", return_value=loop):
            state.changed()
        update = loop.call_later.call_args.args[1]
        state_type.dispose(state)
        timer.cancel.assert_called_once_with()
        update()
        state.setState.assert_not_called()
        state.editors["script.py"].dispose.assert_called_once_with()
        state.find_field.dispose.assert_called_once_with()
        state.editor_focus.dispose.assert_called_once_with()

    async def test_shutdown_blocks_late_start_pause_and_stop_actions(self):
        _, state = self.state()
        state.controller.runner = SimpleNamespace(start=AsyncMock(), pause=AsyncMock(), stop=AsyncMock())
        state.controller.begin_close()
        await state.controller.start()
        await state.controller.toggle_pause()
        await state.controller.stop()
        state.controller.runner.start.assert_not_awaited()
        state.controller.runner.pause.assert_not_awaited()
        state.controller.runner.stop.assert_not_awaited()


class HostLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def mocks(self, host, events):
        controller = SimpleNamespace(
            begin_close=Mock(side_effect=lambda: events.append("begin_close")),
            save_all=Mock(side_effect=lambda: events.append("save")),
            close=AsyncMock(side_effect=lambda: events.append("controller.close")),
        )
        hotkeys = SimpleNamespace(close=AsyncMock(side_effect=lambda: events.append("hotkeys.close")))
        inspection = SimpleNamespace(close=Mock(side_effect=lambda: events.append("inspection.close")))
        stack = ExitStack()
        stack.enter_context(patch("rabbit_app.controller.AppController", return_value=controller))
        stack.enter_context(patch("rabbit_app.hotkeys.Hotkeys", return_value=hotkeys))
        stack.enter_context(patch("rabbit_app.inspection.Inspection", return_value=inspection))
        stack.enter_context(patch("rabbit_app.ui.app.RabbitApp", side_effect=lambda *args: SimpleNamespace(on_exit=args[-1])))
        stack.enter_context(patch("flut.run_app_async", side_effect=host))
        self.addCleanup(stack.close)
        return controller, hotkeys, inspection

    async def test_native_close_awaits_cleanup_before_flut_teardown(self):
        from rabbit_app.__main__ import run

        events = []

        async def host(app, **options):
            try:
                self.assertTrue(asyncio.iscoroutinefunction(options["on_close"]))
                await options["on_close"]()
                await options["on_close"]()
            finally:
                events.append("engine.shutdown")

        controller, hotkeys, inspection = self.mocks(host, events)
        await run()
        self.assertEqual(events, ["begin_close", "save", "inspection.close", "hotkeys.close", "controller.close", "engine.shutdown"])
        controller.begin_close.assert_called_once_with()
        controller.save_all.assert_called_once_with()
        controller.close.assert_awaited_once_with()
        hotkeys.close.assert_awaited_once_with()
        inspection.close.assert_called_once_with()

    async def test_menu_exit_uses_the_same_cleanup_and_unwinds_flut(self):
        from rabbit_app.__main__ import run

        events, actions = [], []

        async def host(app, **options):
            try:
                actions.append(asyncio.create_task(app.on_exit()))
                await asyncio.Future()
            finally:
                events.append("engine.shutdown")

        self.mocks(host, events)
        await asyncio.wait_for(run(), 2)
        await asyncio.gather(*actions)
        self.assertEqual(events, ["begin_close", "save", "inspection.close", "hotkeys.close", "controller.close", "engine.shutdown"])

    async def test_cleanup_still_runs_when_save_fails(self):
        from rabbit_app.__main__ import run

        events = []

        async def host(app, **options):
            try:
                await options["on_close"]()
            finally:
                events.append("engine.shutdown")

        controller, hotkeys, inspection = self.mocks(host, events)
        controller.save_all.side_effect = OSError("Cannot save")
        with self.assertRaisesRegex(OSError, "Cannot save"):
            await run()
        self.assertEqual(events, ["begin_close", "inspection.close", "hotkeys.close", "controller.close", "engine.shutdown"])
        hotkeys.close.assert_awaited_once_with()
        inspection.close.assert_called_once_with()
        controller.close.assert_awaited_once_with()


class InspectorLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_late_cursor_watch_does_not_restart_after_close(self):
        inspection = Inspection.__new__(Inspection)
        inspection.closed = False
        inspection._watchers = set()
        inspection.cursor = AsyncMock()
        inspection.close()
        callback = Mock()
        await inspection.watch_cursor(callback, asyncio.Event(), lambda: "native")
        inspection.cursor.assert_not_awaited()
        callback.assert_not_called()

    async def test_inflight_cursor_sample_does_not_update_ui_after_close(self):
        inspection = Inspection.__new__(Inspection)
        inspection.closed = False
        inspection._watchers = set()
        started = asyncio.Event()
        result = asyncio.get_running_loop().create_future()

        async def cursor(mode):
            started.set()
            return await result

        inspection.cursor = cursor
        callback, stopped = Mock(), asyncio.Event()
        task = asyncio.create_task(inspection.watch_cursor(callback, stopped, lambda: "native"))
        await started.wait()
        inspection.close()
        result.set_result({"x": 1, "y": 2})
        await task
        callback.assert_not_called()
        self.assertTrue(stopped.is_set())
        self.assertEqual(inspection._watchers, set())

    async def test_inflight_window_refresh_skips_setstate_after_inspection_closes(self):
        from rabbit_app.ui.tools import WindowsDialogState

        result = asyncio.get_running_loop().create_future()
        started = asyncio.Event()

        async def windows():
            started.set()
            return await result

        inspection = SimpleNamespace(closed=False, windows=windows)
        state = SimpleNamespace(alive=True, loading=False, widget=SimpleNamespace(inspection=inspection),
                                setState=Mock(side_effect=lambda action: action()), windows=None, error="")
        task = asyncio.create_task(WindowsDialogState.refresh(state))
        await started.wait()
        state.setState.assert_called_once()
        inspection.closed = True
        result.set_result([])
        await task
        state.setState.assert_called_once()  # Only the pre-close loading indicator.
        self.assertIsNone(state.windows)