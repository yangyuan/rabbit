import asyncio
from functools import partial
import inspect
import sys

from flut.dart.ui import Brightness, Color, FontWeight, Size
from flut.flutter.material import ButtonStyle, ColorScheme, Colors, Divider, DynamicSchemeVariant, IconButton, Icons, InputBorder, InputDecoration, ListTile, MaterialApp, MenuBar, MenuItemButton, Scaffold, SubmenuButton, TextButton, TextField, Theme, ThemeData, ThemeMode, Tooltip
from flut.flutter.painting import Border, BorderSide, BoxDecoration, EdgeInsets, TextStyle
from flut.flutter.rendering import CrossAxisAlignment, MainAxisAlignment
from flut.flutter.scheduler.binding import SchedulerBinding
from flut.flutter.services import Clipboard, ClipboardData, KeyDownEvent, LogicalKeyboardKey, TextSelection
from flut.flutter.widgets import Builder, CallbackShortcuts, Column, Container, Expanded, FocusNode, Icon, LayoutBuilder, ListView, Padding, Row, SizedBox, State, StatefulWidget, Text, TextEditingController, WidgetStateProperty
from flut.flutter.widgets.focus_manager import KeyEventResult

from ..editing import character_index, indent_selection, replace_selection, selection_offset
from ..hotkeys import normalize_shortcut
from ..workspace import Workspace
from .dialogs import WorkspaceDialog, message, prompt, show_dialog
from .tools import CursorDialog, SettingsDialog, WindowsDialog, event_shortcut, shortcut_activator


class RabbitApp(StatefulWidget):
    def __init__(self, controller, hotkeys, inspection, on_exit):
        super().__init__()
        self.controller, self.hotkeys, self.inspection = controller, hotkeys, inspection
        self.on_exit = on_exit

    def createState(self):
        return RabbitAppState()


class RabbitAppState(State[RabbitApp]):
    def initState(self):
        self.controller = self.widget.controller
        self.controller.add_listener(self.changed)
        self.alive = True
        self.update_pending = False
        self._update_timer = None
        self.editors = {}
        self.editor_focus = FocusNode(onKeyEvent=self.on_key)
        self.find_field = TextEditingController()
        self.replace_field = TextEditingController()
        self.output_field = TextEditingController()
        self.show_find = False
        self.output_visible = True
        self.context_ready = None
        self.startup_done = False
        self.startup_scheduled = False
        self._updating = False
        self.widget.hotkeys.on_action = self.hotkey

    def stop_updates(self):
        self.alive = False
        if self._update_timer is not None:
            self._update_timer.cancel()
            self._update_timer = None
        self.update_pending = False
        self.controller.remove_listener(self.changed)
        self.widget.hotkeys.on_action = lambda action: None

    def dispose(self):
        self.stop_updates()
        for editor in self.editors.values():
            editor.dispose()
        self.find_field.dispose()
        self.replace_field.dispose()
        self.output_field.dispose()
        self.editor_focus.dispose()

    def changed(self):
        if self.controller.closing:
            self.stop_updates()
            return
        if not self.alive or self.update_pending:
            return
        self.update_pending = True

        def update():
            self.update_pending = False
            self._update_timer = None
            if self.alive and not self.controller.closing:
                self.setState(lambda: None)

        self._update_timer = asyncio.get_running_loop().call_later(0.03, update)

    async def run(self, operation):
        if not self.alive:
            return
        try:
            result = operation()
            if inspect.isawaitable(result):
                await result
        except Exception as error:
            if self.alive and self.context_ready:
                await message(self.context_ready, "Rabbit", str(error))

    async def startup(self):
        if self.startup_done:
            return
        self.startup_done = True
        try:
            self.controller.discover()
        except Exception as error:
            await message(self.context_ready, "Rabbit files", str(error))
        if self.controller.workspace is None:
            await self.choose_workspace()
        else:
            await self.configure_hotkeys()

    async def configure_hotkeys(self):
        if not self.alive:
            return
        try:
            await self.widget.hotkeys.configure(self.controller.settings["hotkeys"])
            self.controller.notice = self.widget.hotkeys.error
        except Exception as error:
            self.controller.notice = str(error)
        self.controller.notify()

    def hotkey(self, action):
        operations = {"start": self.controller.start, "pause": self.controller.toggle_pause, "stop": self.controller.stop}
        if self.alive:
            asyncio.create_task(self.run(operations[action]))

    async def resolve_dirty(self):
        if not self.controller.dirty:
            return True
        result = await message(self.context_ready, "Unsaved scripts", "Save changes before continuing?",
                               (("Cancel", "cancel"), ("Discard", "discard"), ("Save all", "save")))
        if result == "save":
            self.controller.save_all()
            return True
        if result == "discard":
            self.controller.discard_all()
            return True
        return False

    async def choose_workspace(self):
        if self.controller.runner.active:
            await message(self.context_ready, "Rabbit files", "Stop the active script before changing the storage folder.")
            return
        if not await self.resolve_dirty():
            return
        location = self.controller.workspace.root.parent if self.controller.workspace else None
        selected = await show_dialog(context=self.context_ready, builder=lambda context: WorkspaceDialog(location))
        if selected:
            workspace = await asyncio.to_thread(Workspace.choose, selected)
            self.controller.open_workspace(workspace)
            for editor in self.editors.values():
                editor.dispose()
            self.editors.clear()
            await self.configure_hotkeys()

    async def create_script(self):
        if self.controller.workspace is None:
            await self.choose_workspace()
        if self.controller.workspace is None:
            return
        name = await prompt(self.context_ready, "New script", "File name", "script.py")
        if name:
            self.controller.create_script(name)
            self.editor_focus.requestFocus()

    async def remove_script(self):
        document = self.controller.current
        if document is None:
            return
        result = await message(self.context_ready, "Delete script", f"Delete {document.name}?",
                               (("Cancel", False), ("Delete", True)))
        if result:
            self.controller.remove_current()
            editor = self.editors.pop(document.name, None)
            if editor:
                editor.dispose()

    async def settings(self):
        if self.controller.runner.active:
            await message(self.context_ready, "Settings", "Stop the active script before changing settings.")
            return
        await self.widget.hotkeys.suspend()
        try:
            result = await show_dialog(context=self.context_ready, builder=lambda context: SettingsDialog(self.controller.settings))
            if result:
                self.controller.save_settings(result["python"], result["hotkeys"])
        finally:
            await self.configure_hotkeys()

    async def exit(self):
        await self.widget.on_exit()

    def editor(self):
        document = self.controller.current
        if document is None:
            return None
        if document.name not in self.editors:
            editor = TextEditingController(text=document.text)
            self.editors[document.name] = editor

            def changed():
                if not self._updating and self.alive:
                    self.controller.edit(editor.text, document.name)
                    self.changed()

            editor.addListener(changed)
        editor = self.editors[document.name]
        if editor.text != document.text:
            self._updating = True
            try:
                editor.text = document.text
            finally:
                self._updating = False
        return editor

    def apply_text(self, editor, text, start, end=None):
        has_selection = getattr(editor, "selection", None) is not None
        self._updating = True
        try:
            editor.text = text
            if has_selection:
                editor.selection = TextSelection(baseOffset=start, extentOffset=start if end is None else end)
        finally:
            self._updating = False
        name = next(name for name, value in self.editors.items() if value is editor)
        self.controller.edit(text, name)
        self.editor_focus.requestFocus()

    async def copy(self, cut=False):
        editor = self.editor()
        selection = getattr(editor, "selection", None)
        if selection is None:
            return
        start, end = sorted((character_index(editor.text, selection.baseOffset), character_index(editor.text, selection.extentOffset)))
        if start == end:
            return
        Clipboard.setData(ClipboardData(text=editor.text[start:end]))
        if cut:
            text, cursor = replace_selection(editor.text, selection.baseOffset, selection.extentOffset, "")
            self.apply_text(editor, text, cursor)

    async def paste(self):
        editor = self.editor()
        selection = getattr(editor, "selection", None)
        if selection is None:
            return
        data = Clipboard.getData("text/plain")
        if data and data.text is not None:
            text, cursor = replace_selection(editor.text, selection.baseOffset, selection.extentOffset, data.text)
            self.apply_text(editor, text, cursor)

    def select_all(self):
        editor = self.editor()
        if getattr(editor, "selection", None) is not None:
            editor.selection = TextSelection(baseOffset=0, extentOffset=selection_offset(editor.text, len(editor.text)))
            self.editor_focus.requestFocus()

    def find(self, reverse=False):
        editor = self.editor()
        selection = getattr(editor, "selection", None)
        query = self.find_field.text
        if selection is None or not query:
            return
        position = character_index(editor.text, selection.baseOffset if reverse else selection.extentOffset)
        if reverse:
            found = editor.text.rfind(query, 0, position)
            if found < 0:
                found = editor.text.rfind(query)
        else:
            found = editor.text.find(query, position)
            if found < 0:
                found = editor.text.find(query)
        if found >= 0:
            editor.selection = TextSelection(baseOffset=selection_offset(editor.text, found), extentOffset=selection_offset(editor.text, found + len(query)))
            self.editor_focus.requestFocus()

    def replace(self, all_matches=False):
        editor = self.editor()
        query = self.find_field.text
        if not editor or not query:
            return
        if all_matches:
            updated = editor.text.replace(query, self.replace_field.text)
            self.apply_text(editor, updated, 0)
            return
        selection = getattr(editor, "selection", None)
        if selection is None:
            return
        start, end = sorted((character_index(editor.text, selection.baseOffset), character_index(editor.text, selection.extentOffset)))
        if editor.text[start:end] == query:
            text, cursor = replace_selection(editor.text, selection.baseOffset, selection.extentOffset, self.replace_field.text)
            self.apply_text(editor, text, cursor)
        self.find()

    def on_key(self, event):
        if not isinstance(event, KeyDownEvent):
            return KeyEventResult.ignored
        shortcut = event_shortcut(event)
        for action, value in self.controller.settings["hotkeys"].items():
            if value and shortcut and value.casefold() == shortcut.casefold():
                if not self.widget.hotkeys.active:
                    self.hotkey(action)
                return KeyEventResult.handled
        primary = "Meta" if sys.platform == "darwin" else "Ctrl"
        commands = {
            f"{primary}+S": self.controller.save,
            normalize_shortcut(f"{primary}+Shift+S"): self.controller.save_all,
            f"{primary}+N": self.create_script,
            f"{primary}+F": lambda: self.setState(lambda: setattr(self, "show_find", not self.show_find)),
        }
        if shortcut in commands:
            asyncio.create_task(self.run(commands[shortcut]))
            return KeyEventResult.handled
        editor = self.editor()
        selection = getattr(editor, "selection", None)
        if selection is not None and self.editor_focus.hasFocus and shortcut in ("Tab", "Shift+Tab"):
            text, start, end = indent_selection(editor.text, selection.baseOffset, selection.extentOffset, shortcut == "Shift+Tab")
            self.apply_text(editor, text, start, end)
            return KeyEventResult.handled
        return KeyEventResult.ignored

    def shortcuts(self):
        primary = "Meta" if sys.platform == "darwin" else "Ctrl"
        bindings = {
            shortcut_activator(f"{primary}+S"): partial(self.run, self.controller.save),
            shortcut_activator(f"{primary}+Shift+S"): partial(self.run, self.controller.save_all),
            shortcut_activator(f"{primary}+N"): partial(self.run, self.create_script),
            shortcut_activator(f"{primary}+F"): lambda: self.setState(lambda: setattr(self, "show_find", not self.show_find)),
        }
        for action, value in self.controller.settings["hotkeys"].items():
            activator = shortcut_activator(value)
            if activator is not None:
                bindings[activator] = lambda action=action: self.hotkey(action) if not self.widget.hotkeys.active else None
        return bindings

    def menu(self, context):
        runner = self.controller.runner
        has_script = self.controller.current is not None
        has_selection = getattr(self.editor(), "selection", None) is not None
        button_style = ButtonStyle(padding=WidgetStateProperty.all(EdgeInsets.all(12)),
                                   minimumSize=WidgetStateProperty.all(Size(64, 24)))

        def item(label, callback, enabled=True):
            return MenuItemButton(style=button_style, onPressed=partial(self.run, callback) if enabled else None, child=Text(label))

        menus = [
            SubmenuButton(style=button_style, child=Text("File"), menuChildren=[
                item("New script", self.create_script), item("Save", self.controller.save, has_script),
                item("Save all", self.controller.save_all, self.controller.dirty), Divider(),
                SubmenuButton(style=button_style, child=Text("Scripts"), menuChildren=[
                    item(script.name, lambda name=script.name: self.controller.select(name)) for script in self.controller.scripts()
                ]),
                item("Delete script", self.remove_script, has_script), item("Storage folder...", self.choose_workspace),
                Divider(), item("Settings...", self.settings, self.controller.workspace is not None and not runner.active), item("Exit", self.exit),
            ]),
            SubmenuButton(style=button_style, child=Text("Edit"), menuChildren=[
                item("Cut", lambda: self.copy(True), has_selection), item("Copy", self.copy, has_selection),
                item("Paste", self.paste, has_selection), item("Select all", self.select_all, has_selection),
                Divider(), item("Find and replace", lambda: self.setState(lambda: setattr(self, "show_find", not self.show_find)), has_script),
            ]),
            SubmenuButton(style=button_style, child=Text("Run"), menuChildren=[
                item("Start", self.controller.start, has_script and not runner.active),
                item("Resume" if runner.state == "paused" else "Pause", self.controller.toggle_pause, runner.state in ("running", "paused")),
                item("End", self.controller.stop, runner.active),
            ]),
            SubmenuButton(style=button_style, child=Text("Tools"), menuChildren=[
                item("Windows...", lambda: show_dialog(context=context, builder=lambda context: WindowsDialog(self.widget.inspection))),
                item("Cursor...", lambda: show_dialog(context=context, builder=lambda context: CursorDialog(self.widget.inspection))),
                Divider(), item("Output", lambda: self.setState(lambda: setattr(self, "output_visible", not self.output_visible))),
            ]),
        ]
        return Row(children=[Expanded(child=MenuBar(children=menus))])

    def toolbar(self, context):
        runner = self.controller.runner
        document = self.controller.current
        colors = Theme.of(context).colorScheme
        return Container(height=42, padding=EdgeInsets.symmetric(horizontal=8),
            decoration=BoxDecoration(border=Border(bottom=BorderSide(color=colors.outlineVariant))),
            child=Row(children=[
                IconButton(icon=Icon(Icons.play_arrow, color=colors.primary), tooltip="Start", onPressed=partial(self.run, self.controller.start) if document and not runner.active else None),
                IconButton(icon=Icon(Icons.play_arrow if runner.state == "paused" else Icons.pause), tooltip="Resume" if runner.state == "paused" else "Pause",
                           onPressed=partial(self.run, self.controller.toggle_pause) if runner.state in ("running", "paused") else None),
                IconButton(icon=Icon(Icons.stop, color=colors.error), tooltip="End", onPressed=partial(self.run, self.controller.stop) if runner.active else None),
                SizedBox(width=8),
                IconButton(icon=Icon(Icons.save_outlined), tooltip="Save", onPressed=partial(self.run, self.controller.save) if document else None),
                Expanded(child=Text((document.name + (" *" if document.dirty else "")) if document else "", maxLines=1, style=TextStyle(fontSize=13))),
                Text(runner.state.capitalize(), style=TextStyle(fontSize=12, color=colors.onSurfaceVariant)), SizedBox(width=10),
            ]))

    def sidebar(self, context):
        colors = Theme.of(context).colorScheme
        scripts = self.controller.scripts()
        return Container(width=225, decoration=BoxDecoration(color=colors.surfaceContainerLow,
            border=Border(right=BorderSide(color=colors.outlineVariant))),
            child=Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
                Container(height=42, padding=EdgeInsets.only(left=16), child=Row(children=[
                    Expanded(child=Text("Scripts", style=TextStyle(fontSize=13, fontWeight=FontWeight.w600))),
                    IconButton(icon=Icon(Icons.refresh, size=18), tooltip="Refresh scripts", onPressed=partial(self.run, self.controller.refresh_scripts)),
                    IconButton(icon=Icon(Icons.add, size=18), tooltip="New script", onPressed=partial(self.run, self.create_script)),
                    IconButton(icon=Icon(Icons.delete_outline, size=18), tooltip="Delete script", onPressed=partial(self.run, self.remove_script) if self.controller.current else None),
                ])),
                Expanded(child=ListView(children=[ListTile(
                    leading=Icon(Icons.code, size=18), dense=True, selected=script.name == self.controller.current_name,
                    title=Text(script.name + (" *" if self.controller.documents.get(script.name) and self.controller.documents[script.name].dirty else ""), maxLines=1),
                    onTap=lambda name=script.name: self.controller.select(name)) for script in scripts])),
            ]))

    def find_bar(self):
        has_selection = getattr(self.editor(), "selection", None) is not None
        return Padding(padding=EdgeInsets.symmetric(horizontal=12, vertical=6), child=Column(children=[
            Row(children=[
                Expanded(child=TextField(controller=self.find_field, decoration=InputDecoration(labelText="Find", isDense=True), onSubmitted=lambda value: self.find())),
                IconButton(icon=Icon(Icons.keyboard_arrow_up), tooltip="Previous match", onPressed=(lambda: self.find(True)) if has_selection else None),
                IconButton(icon=Icon(Icons.keyboard_arrow_down), tooltip="Next match", onPressed=self.find if has_selection else None),
                IconButton(icon=Icon(Icons.close), tooltip="Close search", onPressed=lambda: self.setState(lambda: setattr(self, "show_find", False))),
            ]),
            Row(children=[
                Expanded(child=TextField(controller=self.replace_field, decoration=InputDecoration(labelText="Replace", isDense=True))),
                TextButton(onPressed=self.replace if has_selection else None, child=Text("Replace")),
                TextButton(onPressed=lambda: self.replace(True), child=Text("All")),
            ]),
        ]))

    def output(self, context):
        colors = Theme.of(context).colorScheme
        content = "".join(text for stream, text in self.controller.runner.output)
        if self.output_field.text != content:
            self.output_field.text = content
        return Container(height=170, decoration=BoxDecoration(border=Border(top=BorderSide(color=colors.outlineVariant))),
            child=Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
                SizedBox(height=32, child=Row(children=[SizedBox(width=14), Expanded(child=Text("Output", style=TextStyle(fontSize=12))),
                    IconButton(icon=Icon(Icons.clear_all, size=17), tooltip="Clear output", onPressed=self.controller.runner.clear_output),
                    IconButton(icon=Icon(Icons.close, size=17), tooltip="Hide output", onPressed=lambda: self.setState(lambda: setattr(self, "output_visible", False))),
                ])),
                Expanded(child=TextField(controller=self.output_field, readOnly=True, expands=True, maxLines=None, minLines=None,
                    decoration=InputDecoration(border=InputBorder.none, contentPadding=EdgeInsets.symmetric(horizontal=14, vertical=6)),
                    style=TextStyle(fontFamily="monospace", fontSize=12))),
            ]))

    def home(self, context):
        self.context_ready = context
        if not self.startup_done and not self.startup_scheduled:
            self.startup_scheduled = True
            loop = asyncio.get_running_loop()

            def load(timestamp):
                if self.alive and not loop.is_closed():
                    loop.create_task(self.run(self.startup))

            SchedulerBinding.instance.addPostFrameCallback(load)
        colors = Theme.of(context).colorScheme
        editor = self.editor()
        if editor:
            content = TextField(controller=editor, focusNode=self.editor_focus, expands=True, maxLines=None, minLines=None,
                style=TextStyle(fontFamily="monospace", fontSize=14, height=1.5),
                decoration=InputDecoration(border=InputBorder.none, contentPadding=EdgeInsets.all(16)))
            selection = getattr(editor, "selection", None)
            if selection is None:
                line_count = editor.text.count("\n") + 1
                status = f"{line_count} lines"
            else:
                position = character_index(editor.text, selection.extentOffset)
                line = editor.text.count("\n", 0, position) + 1
                column = position - editor.text.rfind("\n", 0, position)
                status = f"Ln {line}, Col {column}"
        else:
            content = Column(mainAxisAlignment=MainAxisAlignment.center, children=[
                Icon(Icons.description_outlined, size=36, color=colors.onSurfaceVariant), SizedBox(height=16),
                TextButton(onPressed=partial(self.run, self.create_script if self.controller.workspace else self.choose_workspace),
                             child=Text("New script" if self.controller.workspace else "Choose storage folder")),
            ])
            status = ""
        return CallbackShortcuts(bindings=self.shortcuts(), child=Scaffold(body=Column(children=[
            self.menu(context),
            Expanded(child=LayoutBuilder(builder=lambda context, constraints: Row(children=[
                self.sidebar(context) if constraints.maxWidth >= 760 else SizedBox(width=0),
                Expanded(child=Column(children=[
                    self.toolbar(context),
                    self.find_bar() if self.show_find else SizedBox(height=0),
                    Expanded(child=content),
                    self.output(context) if self.output_visible and constraints.maxHeight >= 400 else SizedBox(height=0),
                ])),
            ]))),
            Container(height=26, padding=EdgeInsets.symmetric(horizontal=12), color=colors.surfaceContainerLow,
                child=Row(children=[
                    Expanded(child=Tooltip(message=self.controller.notice or "", child=Text(self.controller.notice or "", maxLines=1,
                        style=TextStyle(fontSize=11, color=colors.onSurfaceVariant)))),
                    Text(status, style=TextStyle(fontSize=11)),
                ])),
        ])))

    def build(self, context):
        def theme(brightness):
            return ThemeData(useMaterial3=True, colorScheme=ColorScheme.fromSeed(
                seedColor=Color(0xFFB8D4F0), brightness=brightness,
                dynamicSchemeVariant=DynamicSchemeVariant.neutral, surfaceTint=Colors.transparent))

        return MaterialApp(title="Rabbit", debugShowCheckedModeBanner=False,
            theme=theme(Brightness.light), darkTheme=theme(Brightness.dark), themeMode=ThemeMode.system,
            home=Builder(builder=self.home))