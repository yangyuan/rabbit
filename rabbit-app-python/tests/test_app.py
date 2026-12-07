import asyncio
from functools import partial
import inspect
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from rabbit_app.controller import AppController
from rabbit_app.editing import character_index, indent_selection, replace_selection, selection_offset
from rabbit_app.execution import ScriptRunner, python_command
from rabbit_app.hotkeys import normalize_shortcut, validate_hotkeys
from rabbit_app.inspection import Inspection
from rabbit_app.workspace import Workspace, discover_workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_discovery_priority_without_creating_folders(self):
        home, project, current = [self.root / name for name in ("home", "project", "current")]
        for directory in (home, project, current):
            directory.mkdir()
        self.assertIsNone(discover_workspace(home, project, current))
        self.assertFalse((home / ".rabbit").exists())
        (current / ".rabbit").mkdir()
        self.assertEqual(discover_workspace(home, project, current), (current / ".rabbit").resolve())
        (project / ".rabbit").mkdir()
        self.assertEqual(discover_workspace(home, project, current), (project / ".rabbit").resolve())
        (home / ".rabbit").mkdir()
        self.assertEqual(discover_workspace(home, project, current), (home / ".rabbit").resolve())

    def test_python_scripts_and_path_validation(self):
        workspace = Workspace.choose(str(self.root))
        script = workspace.create("demo.py", "print('hello')\n")
        self.assertEqual(script.path, workspace.root / "scripts" / "demo.py")
        self.assertEqual(workspace.read(script.name), "print('hello')\n")
        for name in ("demo.js", "../escape.py", "folder/demo.py", "folder\\demo.py"):
            with self.assertRaises(ValueError):
                workspace.create(name)
        (workspace.scripts / "ignored.js").write_text("", encoding="utf-8")
        self.assertEqual([script.name for script in workspace.list_scripts()], ["demo.py"])

    def test_atomic_save_keeps_previous_file_on_failure(self):
        workspace = Workspace.choose(str(self.root))
        workspace.create("demo.py", "original")
        with patch("rabbit_app.workspace.os.replace", side_effect=OSError("read only")):
            with self.assertRaises(OSError):
                workspace.save("demo.py", "changed")
        self.assertEqual(workspace.read("demo.py"), "original")
        self.assertEqual([path.name for path in workspace.scripts.iterdir()], ["demo.py"])

    def test_settings_round_trip(self):
        workspace = Workspace.choose(str(self.root))
        self.assertEqual(workspace.load_settings(), {})
        settings = {"python": "", "hotkeys": {"start": "F7"}}
        workspace.save_settings(settings)
        self.assertEqual(workspace.load_settings(), settings)

    def test_choose_uses_the_selected_folder_as_parent(self):
        workspace = Workspace.choose(str(self.root))
        self.assertEqual(workspace.root, (self.root / ".rabbit").resolve())
        self.assertEqual(Workspace.choose(str(self.root)).root, workspace.root)

    def test_choose_rejects_the_data_folder_itself(self):
        workspace = Workspace.choose(str(self.root))
        with self.assertRaises(ValueError):
            Workspace.choose(str(workspace.root))
        self.assertFalse((workspace.root / ".rabbit").exists())

    def test_choose_requires_an_existing_parent(self):
        missing = self.root / "missing"
        with self.assertRaises(ValueError):
            Workspace.choose(str(missing))
        self.assertFalse(missing.exists())


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.workspace = Workspace.choose(self.temporary.name)
        self.workspace.create("first.py", "first")
        self.workspace.create("second.py", "second")
        self.controller = AppController()
        self.controller.open_workspace(self.workspace)

    def tearDown(self):
        self.temporary.cleanup()

    def test_switching_preserves_unsaved_documents(self):
        self.controller.select("first.py")
        self.controller.edit("changed")
        self.controller.select("second.py")
        self.controller.select("first.py")
        self.assertEqual(self.controller.current.text, "changed")
        self.assertTrue(self.controller.current.dirty)
        self.assertEqual(self.workspace.read("first.py"), "first")
        self.controller.save()
        self.assertFalse(self.controller.current.dirty)
        self.assertEqual(self.workspace.read("first.py"), "changed")

    def test_create_and_remove_script(self):
        self.controller.create_script("new")
        self.assertEqual(self.controller.current_name, "new.py")
        self.assertIn("import rabbit", self.controller.current.text)
        self.controller.remove_current()
        self.assertFalse((self.workspace.scripts / "new.py").exists())

    def test_cannot_delete_active_script(self):
        self.controller.select("first.py")
        self.controller.runner.state = "running"
        self.controller.runner.script = "first.py"
        with self.assertRaises(ValueError):
            self.controller.remove_current()
        self.assertTrue((self.workspace.scripts / "first.py").exists())

    def test_default_and_custom_python(self):
        self.assertEqual(python_command({})[0], sys.executable)
        override = str(Path(self.temporary.name) / "custom-python")
        self.assertEqual(python_command({"python": override})[0], override)
        self.assertEqual(python_command({})[1], "-u")


class WorkerProcessTests(unittest.TestCase):
    def test_non_macos_worker_does_not_load_appkit(self):
        from rabbit_app.worker import configure_worker_process

        with patch("rabbit_app.worker.sys.platform", "win32"), patch("rabbit.backends.darwin.library") as library:
            configure_worker_process()
        library.assert_not_called()

    def test_macos_worker_disables_dock_activation_and_releases_pool(self):
        from rabbit_app.worker import configure_worker_process

        get_class = Mock(return_value=101)
        selector = lambda name: name
        message = Mock(return_value=102)
        set_policy = Mock(return_value=True)
        pool_push, pool_pop = Mock(return_value=103), Mock()
        bindings = {
            "objc_getClass": get_class,
            "sel_registerName": selector,
            "objc_autoreleasePoolPush": pool_push,
            "objc_autoreleasePoolPop": pool_pop,
        }
        with (
            patch("rabbit_app.worker.sys.platform", "darwin"),
            patch("rabbit.backends.darwin.library", return_value=Mock()) as library,
            patch("rabbit.backends.darwin.bind", side_effect=lambda handle, name, result, arguments: bindings[name]),
            patch("rabbit_app.worker.ctypes.CFUNCTYPE", side_effect=[Mock(return_value=message), Mock(return_value=set_policy)]),
        ):
            configure_worker_process()
        self.assertEqual([arguments.args[0] for arguments in library.call_args_list], ["AppKit", "objc"])
        get_class.assert_called_once_with(b"NSApplication")
        message.assert_called_once_with(101, b"sharedApplication")
        set_policy.assert_called_once_with(102, b"setActivationPolicy:", 2)
        pool_pop.assert_called_once_with(103)


class EditingTests(unittest.TestCase):
    def test_utf16_selection_preserves_unicode(self):
        text = "A\U0001f600B"
        self.assertEqual(character_index(text, 3), 2)
        self.assertEqual(selection_offset(text, 2), 3)
        self.assertEqual(replace_selection(text, 1, 3, "X"), ("AXB", 2))

    def test_indent_and_outdent(self):
        text, start, end = indent_selection("first\nsecond", 0, 12)
        self.assertEqual(text, "    first\n    second")
        self.assertEqual(indent_selection(text, start, end, True)[0], "first\nsecond")

    def test_shortcuts_are_normalized_and_unique(self):
        self.assertEqual(normalize_shortcut("shift+ctrl+s"), "Ctrl+Shift+S")
        with self.assertRaises(ValueError):
            validate_hotkeys({"start": "F7", "pause": "f7", "stop": "F8"})
        self.assertEqual(validate_hotkeys({"start": "", "pause": "", "stop": "F8"})["start"], "")


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_window_inspection_releases_references(self):
        inspection = Inspection.__new__(Inspection)
        inspection.windows_bot = AsyncMock()
        inspection.windows_bot.window_list.return_value = [
            {"id": 1, "title": "Document", "pid": 42, "bundle_id": "com.example.Editor"},
        ]
        windows = await inspection.windows()
        self.assertIn("bundle_id='com.example.Editor'", windows[0]["selector"])
        inspection.windows_bot.window_release.assert_awaited_once_with(1)

    async def test_cursor_inspection_keeps_ids_and_hashes_separate(self):
        for capability, identifier, cursor_hash in (("cursor_id", 42, None), ("cursor_hash", None, 0)):
            with self.subTest(capability=capability):
                inspection = Inspection.__new__(Inspection)
                inspection.cursor_bot = SimpleNamespace(
                    coordinate_mode=Mock(), position=AsyncMock(return_value=(12.5, 20)),
                    capability=lambda name: name == capability,
                    mouse_get_cursor_id=AsyncMock(return_value=42),
                    mouse_get_cursor_hash=AsyncMock(return_value=0),
                )
                result = await inspection.cursor("native")
                self.assertEqual(result["cursor_id"], identifier)
                self.assertEqual(result["cursor_hash"], cursor_hash)
                self.assertEqual(result["mode"], "native")
                self.assertEqual(result["statement"], "rabbit.coordinate_mode('native')\nawait rabbit.moveto(12.5, 20)")
                self.assertEqual(inspection.cursor_bot.mouse_get_cursor_id.await_count, int(capability == "cursor_id"))
                self.assertEqual(inspection.cursor_bot.mouse_get_cursor_hash.await_count, int(capability == "cursor_hash"))

    async def test_windows_cursor_with_no_id_still_has_a_hash(self):
        inspection = Inspection.__new__(Inspection)
        inspection.cursor_bot = SimpleNamespace(
            coordinate_mode=Mock(), position=AsyncMock(return_value=(12, 20)),
            capability=lambda name: name in ("cursor_id", "cursor_hash"),
            mouse_get_cursor_id=AsyncMock(return_value=0),
            mouse_get_cursor_hash=AsyncMock(return_value=0x89abcdef),
        )
        result = await inspection.cursor()
        self.assertEqual(result["cursor_id"], 0)
        self.assertEqual(result["cursor_hash"], 0x89abcdef)
        inspection.cursor_bot.mouse_get_cursor_id.assert_awaited_once_with()
        inspection.cursor_bot.mouse_get_cursor_hash.assert_awaited_once_with()

    async def test_missing_cursor_image_does_not_hide_the_position(self):
        inspection = Inspection.__new__(Inspection)
        inspection.cursor_bot = SimpleNamespace(
            coordinate_mode=Mock(), position=AsyncMock(return_value=(12, 20)),
            capability=lambda name: name == "cursor_hash",
            mouse_get_cursor_hash=AsyncMock(return_value=None),
        )
        result = await inspection.cursor()
        self.assertEqual((result["x"], result["y"]), (12, 20))
        self.assertIsNone(result["cursor_hash"])

    async def test_unavailable_cursor_position_is_not_unpacked_or_copied(self):
        inspection = Inspection.__new__(Inspection)
        inspection.cursor_bot = SimpleNamespace(
            coordinate_mode=Mock(), position=AsyncMock(return_value=None),
            capability=Mock(), mouse_get_cursor_hash=AsyncMock(),
        )
        self.assertIsNone(await inspection.cursor())
        inspection.cursor_bot.capability.assert_not_called()
        inspection.cursor_bot.mouse_get_cursor_hash.assert_not_awaited()

    async def test_cursor_watcher_recovers_from_an_unavailable_position(self):
        inspection = Inspection.__new__(Inspection)
        inspection._watchers = set()
        inspection.closed = False
        inspection.cursor = AsyncMock(side_effect=[None, {"x": 1, "y": 2}])
        stopped = asyncio.Event()
        received = []

        def update(data, error):
            received.append((data, error))
            if data is not None:
                stopped.set()

        await asyncio.wait_for(inspection.watch_cursor(update, stopped, lambda: "native"), 2)
        self.assertEqual(received, [
            (None, "Cursor position is temporarily unavailable"), ({"x": 1, "y": 2}, ""),
        ])
        self.assertEqual(inspection._watchers, set())

    async def test_runner_rejects_non_python_without_starting(self):
        runner = ScriptRunner()
        with self.assertRaises(ValueError):
            await runner.start(Path(__file__).with_suffix(".js"), "", {})
        self.assertIsNone(runner.process)
        self.assertEqual(runner.state, "idle")


class UIHandlerTests(unittest.IsolatedAsyncioTestCase):
    def test_editor_key_callback_allows_native_clipboard_shortcuts(self):
        from rabbit_app.ui.app import KeyEventResult, RabbitAppState

        state = SimpleNamespace(
            controller=SimpleNamespace(settings={"hotkeys": {}}),
            editor=lambda: SimpleNamespace(text="script"),
            editor_focus=SimpleNamespace(hasFocus=True),
        )
        callback = partial(RabbitAppState.on_key, state)
        event = SimpleNamespace()
        for primary in ("Meta", "Ctrl"):
            for key in ("C", "V", "X", "A"):
                with (
                    self.subTest(shortcut=f"{primary}+{key}"),
                    patch("rabbit_app.ui.app.KeyDownEvent", SimpleNamespace),
                    patch("rabbit_app.ui.app.event_shortcut", return_value=f"{primary}+{key}"),
                ):
                    self.assertEqual(callback(event), KeyEventResult.ignored)

    def test_shortcut_recorder_accepts_one_key_event(self):
        from rabbit_app.ui.tools import KeyEventResult, ShortcutDialogState

        state = SimpleNamespace(field=SimpleNamespace(text=""), value="", setState=lambda callback: callback())
        callback = partial(ShortcutDialogState.on_key, state)
        with patch("rabbit_app.ui.tools.event_shortcut", return_value="F7"):
            self.assertEqual(callback(SimpleNamespace()), KeyEventResult.handled)
        self.assertEqual(state.field.text, "F7")
        self.assertEqual(state.value, "F7")
        with patch("rabbit_app.ui.tools.event_shortcut", return_value=None):
            self.assertEqual(callback(SimpleNamespace()), KeyEventResult.ignored)

    async def test_bound_async_actions_are_dispatched_directly(self):
        from rabbit_app.ui.app import RabbitAppState

        state = SimpleNamespace(alive=True, context_ready=object())
        operation = AsyncMock()
        callback = partial(RabbitAppState.run, state, operation)
        self.assertTrue(inspect.iscoroutinefunction(callback))
        self.assertIsNone(await callback())
        operation.assert_awaited_once_with()

        operation.reset_mock()
        state.alive = False
        await callback()
        operation.assert_not_called()

    async def test_action_errors_still_reach_the_message_dialog(self):
        from rabbit_app.ui.app import RabbitAppState

        state = SimpleNamespace(alive=True, context_ready=object())
        with patch("rabbit_app.ui.app.message", new_callable=AsyncMock) as message:
            await RabbitAppState.run(state, Mock(side_effect=ValueError("Cannot save")))
        message.assert_awaited_once_with(state.context_ready, "Rabbit", "Cannot save")

    async def test_window_loading_waits_for_paint_and_skips_closed_views(self):
        from rabbit_app.ui.tools import WindowsDialogState

        for alive in (True, False):
            with self.subTest(alive=alive):
                binding = SimpleNamespace(addPostFrameCallback=Mock())
                state = SimpleNamespace(refresh=AsyncMock(), widget=SimpleNamespace(inspection=SimpleNamespace(closed=False)))
                with patch("rabbit_app.ui.tools.SchedulerBinding", SimpleNamespace(instance=binding)):
                    WindowsDialogState.initState(state)
                await asyncio.sleep(0)
                self.assertIsNone(state.windows)
                state.refresh.assert_not_called()
                state.alive = alive
                callback = binding.addPostFrameCallback.call_args.args[0]
                self.assertIsNone(callback(None))
                await asyncio.sleep(0)
                self.assertEqual(state.refresh.await_count, int(alive))

    async def test_cursor_loading_waits_for_paint_and_skips_closed_views(self):
        from rabbit_app.ui.tools import CursorDialogState

        for alive in (True, False):
            with self.subTest(alive=alive):
                binding = SimpleNamespace(addPostFrameCallback=Mock())
                inspection = SimpleNamespace(watch_cursor=AsyncMock(), closed=False)
                state = SimpleNamespace(widget=SimpleNamespace(inspection=inspection), update=Mock())
                with (
                    patch("rabbit_app.ui.tools.SchedulerBinding", SimpleNamespace(instance=binding)),
                    patch("rabbit_app.ui.tools.TextEditingController", return_value=SimpleNamespace(text="")),
                ):
                    CursorDialogState.initState(state)
                await asyncio.sleep(0)
                self.assertIsNone(state.data)
                inspection.watch_cursor.assert_not_called()
                state.alive = alive
                callback = binding.addPostFrameCallback.call_args.args[0]
                self.assertIsNone(callback(None))
                await asyncio.sleep(0)
                self.assertEqual(inspection.watch_cursor.await_count, int(alive))


class CursorLogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from rabbit_app.ui.tools import CursorDialogState

        self.dialog = CursorDialogState
        self.field = SimpleNamespace(text="", dispose=Mock())
        self.state = SimpleNamespace(setState=lambda callback: callback())
        self.sample = {"mode": "normalized", "x": 10, "y": 20, "cursor_id": None, "cursor_hash": 0}
        with (
            patch("rabbit_app.ui.tools.SchedulerBinding", SimpleNamespace(instance=Mock())),
            patch("rabbit_app.ui.tools.TextEditingController", return_value=self.field),
        ):
            CursorDialogState.initState(self.state)

    async def test_history_retains_changes_without_position_or_sample_duplicates(self):
        with patch("rabbit_app.ui.tools.time.strftime", return_value="12:34:56"):
            self.dialog.update(self.state, self.sample, "")
            self.dialog.update(self.state, {**self.sample, "x": 30, "y": 40}, "")
            self.assertEqual(len(self.state.cursor_changes), 1)
            self.dialog.update(self.state, {**self.sample, "cursor_hash": 123}, "")
            self.dialog.update(self.state, self.sample, "")
            self.dialog.update(self.state, {**self.sample, "cursor_id": 42}, "")
        self.assertEqual(self.field.text.splitlines(), [
            "12:34:56  ID: 42  Hash: 0",
            "12:34:56  ID: -  Hash: 0",
            "12:34:56  ID: -  Hash: 123",
            "12:34:56  ID: -  Hash: 0",
        ])

    async def test_freeze_stale_samples_and_disposal_do_not_change_history(self):
        self.dialog.update(self.state, self.sample, "")
        self.dialog.toggle_freeze(self.state)
        changed = {**self.sample, "cursor_hash": 123}
        self.dialog.update(self.state, changed, "")
        self.assertEqual(len(self.state.cursor_changes), 1)
        self.dialog.toggle_freeze(self.state)
        self.dialog.update(self.state, changed, "")
        self.assertEqual(len(self.state.cursor_changes), 2)
        self.dialog.update(self.state, {**self.sample, "mode": "native"}, "")
        self.assertEqual(len(self.state.cursor_changes), 2)
        self.dialog.dispose(self.state)
        self.dialog.update(self.state, self.sample, "")
        self.assertEqual(len(self.state.cursor_changes), 2)
        self.assertTrue(self.state.stopped.is_set())
        self.field.dispose.assert_called_once_with()

    async def test_history_is_bounded_and_clear_waits_for_another_change(self):
        for value in range(201):
            self.dialog.update(self.state, {**self.sample, "cursor_hash": value}, "")
        lines = self.field.text.splitlines()
        self.assertEqual(len(lines), 200)
        self.assertTrue(lines[0].endswith("Hash: 200"))
        self.assertTrue(lines[-1].endswith("Hash: 1"))
        self.dialog.clear_log(self.state)
        self.assertEqual(self.field.text, "")
        self.assertEqual(len(self.state.cursor_changes), 0)
        self.dialog.update(self.state, {**self.sample, "cursor_hash": 200}, "")
        self.assertEqual(self.field.text, "")
        self.dialog.update(self.state, {**self.sample, "cursor_hash": 201}, "")
        self.assertEqual(len(self.state.cursor_changes), 1)

    async def test_unavailable_values_are_recorded_without_losing_history_on_errors(self):
        self.dialog.update(self.state, self.sample, "")
        self.dialog.update(self.state, {**self.sample, "cursor_hash": None}, "")
        self.assertTrue(self.field.text.splitlines()[0].endswith("ID: -  Hash: -"))
        previous = self.field.text
        self.dialog.update(self.state, None, "Cursor unavailable")
        self.assertEqual(self.field.text, previous)
        self.dialog.set_mode(self.state, "native")
        self.dialog.update(self.state, {**self.sample, "mode": "native", "cursor_hash": None}, "")
        self.assertEqual(self.field.text, previous)


class CallbackFuture:
    def __init__(self):
        self.callbacks = []
        self.completed = False
        self.value = None
        self.error = None

    @property
    def hasError(self):
        return self.error is not None

    def then(self, callback):
        if self.completed:
            callback(self.value)
        else:
            self.callbacks.append(callback)

    def resolve(self, value=None, error=None):
        self.completed = True
        self.value, self.error = value, error
        for callback in self.callbacks:
            callback(value)
        self.callbacks.clear()


class DialogFutureTests(unittest.IsolatedAsyncioTestCase):
    async def test_dialog_waits_for_callback_completion(self):
        from rabbit_app.ui.dialogs import show_dialog

        future = CallbackFuture()
        with patch("rabbit_app.ui.dialogs.showDialog", return_value=future):
            task = asyncio.create_task(show_dialog(context=None, builder=lambda context: None))
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            future.resolve("selected workspace")
            self.assertEqual(await task, "selected workspace")

    async def test_dismissed_and_already_completed_dialog(self):
        from rabbit_app.ui.dialogs import show_dialog

        future = CallbackFuture()
        future.resolve()
        with patch("rabbit_app.ui.dialogs.showDialog", return_value=future):
            self.assertIsNone(await show_dialog(context=None, builder=lambda context: None))

    async def test_dialog_errors_propagate(self):
        from rabbit_app.ui.dialogs import show_dialog

        future = CallbackFuture()
        future.resolve(error="Dialog failed")
        with patch("rabbit_app.ui.dialogs.showDialog", return_value=future):
            with self.assertRaisesRegex(RuntimeError, "Dialog failed"):
                await show_dialog(context=None, builder=lambda context: None)

    async def test_late_completion_after_cancellation(self):
        from rabbit_app.ui.dialogs import show_dialog

        future = CallbackFuture()
        with patch("rabbit_app.ui.dialogs.showDialog", return_value=future):
            task = asyncio.create_task(show_dialog(context=None, builder=lambda context: None))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            future.resolve("late result")
            await asyncio.sleep(0)
            self.assertTrue(task.cancelled())


class EditorSelectionCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    def editor_state(self):
        from rabbit_app.ui.app import RabbitAppState

        editor = SimpleNamespace(text="first first")
        state = SimpleNamespace(
            editor=lambda: editor,
            editors={"script.py": editor},
            controller=SimpleNamespace(edit=Mock()),
            editor_focus=SimpleNamespace(requestFocus=Mock()),
            find_field=SimpleNamespace(text="first"),
            replace_field=SimpleNamespace(text="second"),
            _updating=False,
        )
        state.apply_text = lambda *arguments: RabbitAppState.apply_text(state, *arguments)
        return RabbitAppState, state, editor

    async def test_custom_commands_do_not_require_a_missing_selection(self):
        app_state, state, editor = self.editor_state()
        with patch("rabbit_app.ui.app.Clipboard.getData") as clipboard:
            await app_state.copy(state)
            await app_state.paste(state)
            app_state.select_all(state)
            app_state.find(state)
            app_state.replace(state)
        clipboard.assert_not_called()
        state.controller.edit.assert_not_called()
        self.assertEqual(editor.text, "first first")
        self.assertFalse(hasattr(editor, "selection"))

    async def test_replace_all_works_without_selection(self):
        app_state, state, editor = self.editor_state()
        app_state.replace(state, True)
        self.assertEqual(editor.text, "second second")
        state.controller.edit.assert_called_once_with("second second", "script.py")
        state.editor_focus.requestFocus.assert_called_once()
        self.assertFalse(hasattr(editor, "selection"))


if __name__ == "__main__":
    unittest.main()