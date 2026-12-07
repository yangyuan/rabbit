import asyncio
from collections import deque
from functools import partial
import sys
import time

from flut.flutter.material import IconButton, Icons, InputDecoration, ListTile, TextButton, TextField, Theme
from flut.flutter.painting import EdgeInsets, TextStyle
from flut.flutter.rendering import CrossAxisAlignment, MainAxisAlignment, MainAxisSize
from flut.flutter.scheduler.binding import SchedulerBinding
from flut.flutter.services import Clipboard, ClipboardData, HardwareKeyboard, KeyDownEvent, LogicalKeyboardKey
from flut.flutter.widgets import CallbackShortcuts, Column, Expanded, FocusNode, Icon, KeyEventResult, ListView, Navigator, Row, SingleActivator, SizedBox, State, StatefulWidget, Text, TextEditingController

from ..hotkeys import key_chord, normalize_shortcut, validate_hotkeys
from .dialogs import DialogFrame, show_dialog


def event_shortcut(event):
    if not isinstance(event, KeyDownEvent):
        return None
    key = event.logicalKey
    modifiers = (
        LogicalKeyboardKey.controlLeft, LogicalKeyboardKey.controlRight,
        LogicalKeyboardKey.altLeft, LogicalKeyboardKey.altRight,
        LogicalKeyboardKey.shiftLeft, LogicalKeyboardKey.shiftRight,
        LogicalKeyboardKey.metaLeft, LogicalKeyboardKey.metaRight,
    )
    if key in modifiers:
        return None
    names = {
        LogicalKeyboardKey.space: "Space", LogicalKeyboardKey.enter: "Enter",
        LogicalKeyboardKey.escape: "Escape", LogicalKeyboardKey.tab: "Tab",
        LogicalKeyboardKey.arrowUp: "Up", LogicalKeyboardKey.arrowDown: "Down",
        LogicalKeyboardKey.arrowLeft: "Left", LogicalKeyboardKey.arrowRight: "Right",
        LogicalKeyboardKey.backspace: "Backspace", LogicalKeyboardKey.delete: "Delete",
    }
    keyboard = HardwareKeyboard.instance
    prefix = [name for enabled, name in ((keyboard.isControlPressed, "Ctrl"), (keyboard.isAltPressed, "Alt"),
                                         (keyboard.isShiftPressed, "Shift"), (keyboard.isMetaPressed, "Meta")) if enabled]
    label = names.get(key, key.keyLabel)
    return normalize_shortcut("+".join([*prefix, label])) if label else None


def shortcut_activator(value):
    if not value:
        return None
    chord = key_chord(value)
    names = {
        "space": LogicalKeyboardKey.space, "enter": LogicalKeyboardKey.enter,
        "return": LogicalKeyboardKey.enter, "escape": LogicalKeyboardKey.escape,
        "esc": LogicalKeyboardKey.escape, "tab": LogicalKeyboardKey.tab,
        "up": LogicalKeyboardKey.arrowUp, "down": LogicalKeyboardKey.arrowDown,
        "left": LogicalKeyboardKey.arrowLeft, "right": LogicalKeyboardKey.arrowRight,
        "backspace": LogicalKeyboardKey.backspace, "delete": LogicalKeyboardKey.delete,
        "home": LogicalKeyboardKey.home, "end": LogicalKeyboardKey.end,
        "pageup": LogicalKeyboardKey.pageUp, "pagedown": LogicalKeyboardKey.pageDown,
    }
    key = names.get(chord.key.lower())
    if key is None and len(chord.key) == 1:
        key = LogicalKeyboardKey(ord(chord.key.lower()))
    if key is None and chord.key.lower().startswith("f") and chord.key[1:].isdigit():
        key = getattr(LogicalKeyboardKey, chord.key.lower(), None)
    return SingleActivator(key, control=chord.control, alt=chord.alt, shift=chord.shift,
                           meta=chord.meta, includeRepeats=False) if key is not None else None


class ShortcutDialog(StatefulWidget):
    def createState(self):
        return ShortcutDialogState()


class ShortcutDialogState(State[ShortcutDialog]):
    def initState(self):
        self.value = ""
        self.field = TextEditingController()
        self.focus = FocusNode(onKeyEvent=self.on_key)

    def dispose(self):
        self.field.dispose()
        self.focus.dispose()

    def on_key(self, event):
        value = event_shortcut(event)
        if value:
            self.field.text = value
            self.setState(lambda: setattr(self, "value", value))
            return KeyEventResult.handled
        return KeyEventResult.ignored

    def build(self, context):
        return DialogFrame("Record shortcut",
            Column(mainAxisAlignment=MainAxisAlignment.center, children=[
                Icon(Icons.keyboard_outlined, size=32), SizedBox(height=16),
                TextField(controller=self.field, focusNode=self.focus, autofocus=True, readOnly=True,
                          decoration=InputDecoration(hintText="..."), style=TextStyle(fontSize=20)),
            ]),
            [TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Cancel")),
             TextButton(onPressed=(lambda: Navigator.of(context).pop(self.value)) if self.value else None, child=Text("Use shortcut"))],
            width=420, height=250)


class SettingsDialog(StatefulWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings

    def createState(self):
        return SettingsDialogState()


class SettingsDialogState(State[SettingsDialog]):
    def initState(self):
        self.python = TextEditingController(text=self.widget.settings.get("python", ""))
        self.shortcuts = {action: TextEditingController(text=value) for action, value in self.widget.settings["hotkeys"].items()}
        self.error = ""

    def dispose(self):
        self.python.dispose()
        for controller in self.shortcuts.values():
            controller.dispose()

    async def record(self, context, action):
        result = await show_dialog(context=context, builder=lambda context: ShortcutDialog())
        if result:
            self.shortcuts[action].text = result
            self.setState(lambda: None)

    def build(self, context):
        colors = Theme.of(context).colorScheme

        def save():
            try:
                hotkeys = validate_hotkeys({action: field.text for action, field in self.shortcuts.items()})
                Navigator.of(context).pop({"python": self.python.text.strip(), "hotkeys": hotkeys})
            except ValueError as error:
                self.setState(lambda: setattr(self, "error", str(error)))

        rows = []
        for action, label in (("start", "Start"), ("pause", "Pause / Resume"), ("stop", "End")):
            rows.append(Row(children=[
                SizedBox(width=125, child=Text(label)),
                Expanded(child=TextField(controller=self.shortcuts[action], readOnly=True,
                                         onTap=partial(self.record, context, action),
                                         decoration=InputDecoration(isDense=True))),
                IconButton(icon=Icon(Icons.keyboard_outlined), tooltip="Record shortcut",
                           onPressed=partial(self.record, context, action)),
                IconButton(icon=Icon(Icons.clear), tooltip="Disable shortcut", onPressed=lambda action=action: setattr(self.shortcuts[action], "text", "")),
            ]))
            rows.append(SizedBox(height=10))
        return DialogFrame("Settings", Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
            Row(children=[
                Expanded(child=TextField(controller=self.python,
                    decoration=InputDecoration(labelText="Python executable", hintText=sys.executable))),
                IconButton(icon=Icon(Icons.restore), tooltip="Use application Python", onPressed=lambda: setattr(self.python, "text", "")),
            ]),
            SizedBox(height=24), *rows,
            Text(self.error, style=TextStyle(color=colors.error)) if self.error else SizedBox(height=0),
        ]), [TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Cancel")),
             TextButton(onPressed=save, child=Text("Save"))], width=640, height=380)


class WindowsDialog(StatefulWidget):
    def __init__(self, inspection):
        super().__init__()
        self.inspection = inspection

    def createState(self):
        return WindowsDialogState()


class WindowsDialogState(State[WindowsDialog]):
    def initState(self):
        self.windows = None
        self.query = ""
        self.loading = False
        self.error = ""
        self.alive = True
        loop = asyncio.get_running_loop()

        def load(timestamp):
            if self.alive and not self.widget.inspection.closed and not loop.is_closed():
                loop.create_task(self.refresh())

        SchedulerBinding.instance.addPostFrameCallback(load)

    def dispose(self):
        self.alive = False

    async def refresh(self):
        if not self.alive or self.widget.inspection.closed or self.loading:
            return
        self.setState(lambda: setattr(self, "loading", True))
        try:
            windows = await self.widget.inspection.windows()
            if self.alive and not self.widget.inspection.closed:
                self.windows, self.error = windows, ""
        except Exception as error:
            if self.alive and not self.widget.inspection.closed:
                self.error = str(error)
        finally:
            if self.alive and not self.widget.inspection.closed:
                self.setState(lambda: setattr(self, "loading", False))

    def build(self, context):
        colors = Theme.of(context).colorScheme
        query = self.query.casefold()
        windows = [window for window in (self.windows or []) if query in f'{window["title"]} {window["bundle_id"] or ""} {window["pid"]}'.casefold()]
        rows = []
        for window in windows:
            rows.append(ListTile(
                title=Text(window["title"] or "(Untitled)", maxLines=1),
                subtitle=Text(f'PID {window["pid"]} | {window["bundle_id"] or "-"}', maxLines=1),
                dense=True,
                trailing=Row(mainAxisSize=MainAxisSize.min, children=[
                    IconButton(icon=Icon(Icons.content_copy, size=18), tooltip="Copy title",
                               onPressed=partial(Clipboard.setData, ClipboardData(text=window["title"]))),
                    IconButton(icon=Icon(Icons.apps, size=18), tooltip="Copy bundle ID",
                               onPressed=partial(Clipboard.setData, ClipboardData(text=window["bundle_id"])) if window["bundle_id"] else None),
                    IconButton(icon=Icon(Icons.code, size=18), tooltip="Copy window selector",
                               onPressed=partial(Clipboard.setData, ClipboardData(text=window["selector"])) if window["selector"] else None),
                ]),
            ))
        return DialogFrame("Windows", Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
            Row(children=[
                Expanded(child=TextField(onChanged=lambda value: self.setState(lambda: setattr(self, "query", value)),
                    decoration=InputDecoration(labelText="Filter windows", isDense=True, prefixIcon=Icon(Icons.search)))),
                IconButton(icon=Icon(Icons.refresh), tooltip="Refresh", onPressed=None if self.loading else self.refresh),
            ]),
            SizedBox(height=8),
            Text(self.error, style=TextStyle(color=colors.error)) if self.error else Text("Loading..." if self.loading or self.windows is None else f"{len(windows)} windows"),
            Expanded(child=ListView(children=rows)),
        ]), [TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Close"))], width=820, height=560)


class CursorDialog(StatefulWidget):
    def __init__(self, inspection):
        super().__init__()
        self.inspection = inspection

    def createState(self):
        return CursorDialogState()


class CursorDialogState(State[CursorDialog]):
    def initState(self):
        self.mode = "normalized"
        self.data = None
        self.error = ""
        self.frozen = False
        self.alive = True
        self.cursor_changes = deque(maxlen=200)
        self.last_cursor = None
        self.cursor_log = TextEditingController()
        self.stopped = asyncio.Event()
        loop = asyncio.get_running_loop()

        def load(timestamp):
            if self.alive and not self.widget.inspection.closed and not loop.is_closed():
                loop.create_task(self.widget.inspection.watch_cursor(self.update, self.stopped, lambda: self.mode))

        SchedulerBinding.instance.addPostFrameCallback(load)

    def dispose(self):
        self.alive = False
        self.stopped.set()
        self.cursor_log.dispose()

    def update(self, data, error):
        if self.stopped.is_set():
            return
        if data is not None and data["mode"] != self.mode:
            return
        if self.alive and not self.frozen:
            if data is not None:
                cursor = (data["cursor_id"], data["cursor_hash"])
                if cursor != self.last_cursor:
                    self.last_cursor = cursor
                    identifier, cursor_hash = cursor
                    self.cursor_changes.appendleft(
                        f"{time.strftime('%H:%M:%S')}  ID: {identifier if identifier is not None else '-'}  "
                        f"Hash: {cursor_hash if cursor_hash is not None else '-'}"
                    )
                    self.cursor_log.text = "\n".join(self.cursor_changes)
            self.data, self.error = data, error
            self.setState(lambda: None)

    def clear_log(self):
        self.cursor_changes.clear()
        self.cursor_log.text = ""
        self.setState(lambda: None)

    def set_mode(self, mode):
        if self.mode == mode:
            return
        self.mode = mode
        self.frozen = False
        self.data = None
        self.setState(lambda: None)

    def toggle_freeze(self):
        self.setState(lambda: setattr(self, "frozen", not self.frozen))

    def build(self, context):
        data = self.data
        return CallbackShortcuts(bindings={SingleActivator(LogicalKeyboardKey.space, includeRepeats=False): self.toggle_freeze},
            child=DialogFrame("Cursor", Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
            Row(children=[
                *[Expanded(child=TextButton(
                    onPressed=lambda mode=mode: self.set_mode(mode),
                    child=Row(mainAxisSize=MainAxisSize.min, children=[
                        Icon(Icons.check, size=16) if self.mode == mode else SizedBox(width=16),
                        SizedBox(width=6), Text(label),
                    ]),
                )) for mode, label in (("normalized", "Normalized"), ("native", "Native pixels"))],
                IconButton(icon=Icon(Icons.play_arrow if self.frozen else Icons.pause), tooltip="Resume" if self.frozen else "Freeze",
                           autofocus=True, onPressed=self.toggle_freeze),
            ]),
            SizedBox(height=24),
            Text(f'X  {data["x"]:.1f}     Y  {data["y"]:.1f}' if data else "X  -     Y  -", style=TextStyle(fontFamily="monospace", fontSize=24)),
            SizedBox(height=12),
            SizedBox(height=32, child=Row(children=[
                Expanded(child=Text("Cursor changes", style=TextStyle(fontSize=12))),
                IconButton(icon=Icon(Icons.clear_all, size=18), tooltip="Clear log",
                           onPressed=self.clear_log if self.cursor_changes else None),
            ])),
            Expanded(child=TextField(controller=self.cursor_log, readOnly=True, expands=True, maxLines=None, minLines=None,
                style=TextStyle(fontFamily="monospace", fontSize=12),
                decoration=InputDecoration(isDense=True, contentPadding=EdgeInsets.all(8)))),
            SizedBox(height=12),
            Text(self.error, style=TextStyle(color=Theme.of(context).colorScheme.error)) if self.error else SizedBox(height=0),
        ]), [TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Close")),
             TextButton(onPressed=partial(Clipboard.setData, ClipboardData(text=data["statement"])) if data else None, child=Text("Copy position"))],
            width=580, height=480))