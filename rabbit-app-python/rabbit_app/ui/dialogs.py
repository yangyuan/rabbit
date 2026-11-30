import asyncio
from functools import partial
from pathlib import Path

from flut.dart.ui import FontWeight
from flut.flutter.material import Colors, Dialog, IconButton, Icons, InputDecoration, ListTile, TextButton, TextField, Theme, showDialog
from flut.flutter.painting import Border, BorderRadius, BorderSide, BoxDecoration, EdgeInsets, TextStyle
from flut.flutter.rendering import CrossAxisAlignment, MainAxisAlignment
from flut.flutter.scheduler.binding import SchedulerBinding
from flut.flutter.widgets import Column, Container, Expanded, Icon, ListView, MediaQuery, Navigator, Padding, Row, SizedBox, State, StatefulWidget, StatelessWidget, Text, TextEditingController

from ..workspace import PROJECT_ROOT, browse_directories


async def show_dialog(*, context, builder):
    future = showDialog(context=context, builder=builder)
    loop = asyncio.get_running_loop()
    result = loop.create_future()

    def complete(value):
        def resolve():
            if result.done():
                return
            if future.hasError:
                error = future.error
                result.set_exception(error if isinstance(error, Exception) else RuntimeError(str(error)))
            else:
                result.set_result(value)

        if not loop.is_closed():
            loop.call_soon_threadsafe(resolve)

    future.then(complete)
    return await result


class DialogFrame(StatelessWidget):
    def __init__(self, title, body, actions, width=560, height=360, closable=True):
        super().__init__()
        self.title, self.body, self.actions = title, body, actions
        self.width, self.height, self.closable = width, height, closable

    def build(self, context):
        colors = Theme.of(context).colorScheme
        viewport = MediaQuery.of(context).size
        return Dialog(
            backgroundColor=Colors.transparent,
            elevation=0.0,
            insetPadding=EdgeInsets.all(20),
            child=Container(
                width=min(self.width, max(0, viewport.width - 40)),
                height=min(self.height, max(0, viewport.height - 40)),
                decoration=BoxDecoration(color=colors.surface, borderRadius=BorderRadius.circular(12),
                                         border=Border.all(color=colors.outlineVariant)),
                child=Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
                    Container(height=38, padding=EdgeInsets.symmetric(horizontal=12),
                              decoration=BoxDecoration(border=Border(bottom=BorderSide(color=colors.outlineVariant))),
                              child=Row(children=[
                                  Expanded(child=Text(self.title, maxLines=1, style=TextStyle(fontSize=14, fontWeight=FontWeight.w600))),
                                  SizedBox(width=30, height=30, child=IconButton(icon=Icon(Icons.close, size=18), tooltip="Close",
                                      onPressed=(lambda: Navigator.of(context).pop()) if self.closable else None)),
                              ])),
                    Expanded(child=Padding(padding=EdgeInsets.all(20), child=self.body)),
                    Container(padding=EdgeInsets.symmetric(horizontal=16, vertical=10),
                              decoration=BoxDecoration(border=Border(top=BorderSide(color=colors.outlineVariant))),
                              child=Row(mainAxisAlignment=MainAxisAlignment.end, children=self.actions)),
                ]),
            ),
        )


async def message(context, title, text, choices=(('OK', True),)):
    return await show_dialog(context=context, builder=lambda dialog_context: DialogFrame(
        title, Text(text), [TextButton(onPressed=lambda value=value: Navigator.of(dialog_context).pop(value), child=Text(label))
                           for label, value in choices], height=230))


async def prompt(context, title, label, value="", submit="Create"):
    return await show_dialog(context=context, builder=lambda dialog_context: TextPrompt(title, label, value, submit))


class TextPrompt(StatefulWidget):
    def __init__(self, title, label, value, submit):
        super().__init__()
        self.title, self.label, self.value, self.submit = title, label, value, submit

    def createState(self):
        return TextPromptState()


class TextPromptState(State[TextPrompt]):
    def initState(self):
        self.field = TextEditingController(text=self.widget.value)

    def dispose(self):
        self.field.dispose()

    def build(self, context):
        def submit(value=None):
            if self.field.text.strip():
                Navigator.of(context).pop(self.field.text.strip())
        return DialogFrame(self.widget.title,
            TextField(controller=self.field, autofocus=True, onSubmitted=submit, decoration=InputDecoration(labelText=self.widget.label)),
            [TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Cancel")),
             TextButton(onPressed=submit, child=Text(self.widget.submit))], height=220)


class WorkspaceDialog(StatefulWidget):
    def __init__(self, location=None):
        super().__init__()
        self.location = location

    def createState(self):
        return WorkspaceDialogState()


class WorkspaceDialogState(State[WorkspaceDialog]):
    def initState(self):
        self.location = str(self.widget.location or Path.home())
        self.field = TextEditingController(text=self.location)
        self.directories = []
        self.error = ""
        self.loading = True
        self.alive = True
        self.request = 0
        loop = asyncio.get_running_loop()

        def load(timestamp):
            if self.alive and self.request == 0 and not loop.is_closed():
                loop.create_task(self.browse(self.location))

        SchedulerBinding.instance.addPostFrameCallback(load)

    def dispose(self):
        self.alive = False
        self.field.dispose()

    async def browse(self, location=None):
        if not self.alive:
            return
        if location is None:
            location = self.field.text
        self.request += 1
        request = self.request
        self.setState(lambda: setattr(self, "loading", True))
        try:
            current, directories = await asyncio.to_thread(browse_directories, str(location))
            if not self.alive or request != self.request:
                return
            self.location = current
            self.directories = [(name, path) for name, path in directories if name != ".rabbit"]
            self.error = "Choose a storage folder, not .rabbit itself" if Path(current).name == ".rabbit" else ""
            self.field.text = current
        except (OSError, ValueError) as error:
            if self.alive and request == self.request:
                self.error = str(error)
        finally:
            if self.alive and request == self.request:
                self.setState(lambda: setattr(self, "loading", False))

    def build(self, context):
        body = Column(crossAxisAlignment=CrossAxisAlignment.stretch, children=[
            Row(children=[
                IconButton(icon=Icon(Icons.arrow_upward), tooltip="Parent folder", onPressed=partial(self.browse, Path(self.location).parent)),
                IconButton(icon=Icon(Icons.home_outlined), tooltip="Home", onPressed=partial(self.browse, Path.home())),
                IconButton(icon=Icon(Icons.code), tooltip="Application project", onPressed=partial(self.browse, PROJECT_ROOT)),
                Expanded(child=TextField(controller=self.field, onSubmitted=self.browse,
                                         onChanged=lambda value: self.setState(lambda: None),
                                         decoration=InputDecoration(labelText="Parent folder", isDense=True))),
                IconButton(icon=Icon(Icons.arrow_forward), tooltip="Open folder", onPressed=self.browse),
            ]),
            SizedBox(height=12),
            Text(f"Rabbit data: {Path(self.location) / '.rabbit'}", maxLines=2,
                 style=TextStyle(fontSize=12, color=Theme.of(context).colorScheme.onSurfaceVariant)),
            SizedBox(height=8),
            Text(self.error, style=TextStyle(color=Theme.of(context).colorScheme.error)) if self.error else SizedBox(height=0),
            Expanded(child=ListView(children=[
                ListTile(leading=Icon(Icons.folder_outlined), title=Text(name, maxLines=1), dense=True,
                         trailing=Icon(Icons.chevron_right), onTap=partial(self.browse, path)) for name, path in self.directories
            ])),
        ])
        use_folder = None
        if not self.loading and not self.error and self.field.text == self.location:
            use_folder = lambda: Navigator.of(context).pop(self.location)
        actions = [
            TextButton(onPressed=lambda: Navigator.of(context).pop(), child=Text("Cancel")),
            TextButton(onPressed=use_folder, child=Text("Use this folder")),
        ]
        return DialogFrame("Choose where to store Rabbit App files", body, actions, width=700, height=530)