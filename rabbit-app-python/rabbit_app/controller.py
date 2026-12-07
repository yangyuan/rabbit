from dataclasses import dataclass
from pathlib import Path

from .execution import ScriptRunner
from .sounds import ActionSounds
from .workspace import Workspace, discover_workspace


DEFAULT_HOTKEYS = {"start": "F7", "pause": "F6", "stop": "F8"}
SCRIPT_TEMPLATE = '''import asyncio
import rabbit


async def main():
    await rabbit.sleep(2000)
    await rabbit.input("Hello Rabbit!")


asyncio.run(main())
'''


@dataclass
class Document:
    name: str
    text: str
    saved_text: str

    @property
    def dirty(self) -> bool:
        return self.text != self.saved_text


class AppController:
    def __init__(self, sounds=None):
        self.workspace = None
        self._scripts = []
        self.documents = {}
        self.current_name = None
        self.settings = {"python": "", "hotkeys": dict(DEFAULT_HOTKEYS)}
        self.notice = ""
        self._listeners = set()
        self.closing = False
        self.sounds = sounds if sounds is not None else ActionSounds()
        self._run_started = False
        self.runner = ScriptRunner(self._runner_changed)

    def add_listener(self, listener):
        self._listeners.add(listener)

    def remove_listener(self, listener):
        self._listeners.discard(listener)

    def notify(self):
        for listener in tuple(self._listeners):
            listener()

    def _runner_changed(self):
        state = self.runner.state
        if not self.closing:
            if state == "starting":
                self._run_started = False
            elif state in ("running", "paused") and not self._run_started:
                self._run_started = True
                self.sounds.play("start")
            elif state in ("stopped", "completed", "failed") and self._run_started:
                self._run_started = False
                self.sounds.play("stop")
        self.notify()

    def begin_close(self):
        if self.closing:
            return
        self.closing = True
        try:
            self.notify()
        finally:
            self._listeners.clear()

    @property
    def current(self) -> Document | None:
        return self.documents.get(self.current_name)

    @property
    def dirty(self) -> bool:
        return any(document.dirty for document in self.documents.values())

    def discover(self):
        root = discover_workspace()
        if root is not None:
            self.open_workspace(Workspace(root))

    def open_workspace(self, workspace: Workspace):
        if self.runner.active:
            raise ValueError("Stop the active script before changing the storage folder")
        settings = workspace.load_settings()
        hotkeys = settings.get("hotkeys", {})
        if not isinstance(hotkeys, dict):
            raise ValueError("Hotkey settings must be an object")
        python = settings.get("python") or ""
        if not isinstance(python, str):
            raise ValueError("The Python executable setting must be a string")
        scripts = workspace.list_scripts()
        self.workspace = workspace
        self._scripts = scripts
        self.documents = {}
        self.current_name = None
        self.settings = {"python": python,
                         "hotkeys": {name: str(hotkeys.get(name, shortcut)) for name, shortcut in DEFAULT_HOTKEYS.items()}}
        if scripts:
            self.select(scripts[0].name)
        self.notice = ""
        self.notify()

    def scripts(self):
        return list(self._scripts)

    def refresh_scripts(self):
        self._scripts = self.workspace.list_scripts() if self.workspace else []
        if self.current is None and self._scripts:
            self.select(self._scripts[0].name)
        self.notify()

    def select(self, name: str):
        if self.workspace is None:
            raise ValueError("Choose a storage folder first")
        if name not in self.documents:
            content = self.workspace.read(name)
            self.documents[name] = Document(name, content, content)
        self.current_name = name
        self.notify()

    def edit(self, text: str, name: str | None = None):
        document = self.documents.get(name) if name is not None else self.current
        if document is None or document.text == text:
            return
        document.text = text
        self.notify()

    def create_script(self, name: str):
        if self.workspace is None:
            raise ValueError("Choose a storage folder first")
        name = name.strip()
        if not name:
            raise ValueError("A script name is required")
        if not Path(name).suffix:
            name += ".py"
        self.workspace.create(name, SCRIPT_TEMPLATE)
        self._scripts = self.workspace.list_scripts()
        self.select(name)

    def save(self):
        if self.current and self.workspace:
            self.workspace.save(self.current.name, self.current.text)
            self.current.saved_text = self.current.text
            self.notify()

    def save_all(self):
        if self.workspace:
            for document in self.documents.values():
                if document.dirty:
                    self.workspace.save(document.name, document.text)
                    document.saved_text = document.text
            self.notify()

    def discard_all(self):
        for document in self.documents.values():
            document.text = document.saved_text
        self.notify()

    def remove_current(self):
        document = self.current
        if not document or not self.workspace:
            return
        if self.runner.active and self.runner.script == document.name:
            raise ValueError("Stop this script before deleting it")
        self.workspace.remove(document.name)
        del self.documents[document.name]
        self.current_name = None
        scripts = self.workspace.list_scripts()
        self._scripts = scripts
        if scripts:
            self.select(scripts[0].name)
        self.notify()

    def save_settings(self, python: str, hotkeys: dict):
        from .hotkeys import validate_hotkeys

        settings = {"python": python.strip(), "hotkeys": validate_hotkeys(hotkeys)}
        if self.workspace is None:
            raise ValueError("Choose a storage folder first")
        self.workspace.save_settings(settings)
        self.settings = settings
        self.notify()

    async def start(self):
        if self.closing or self.runner.active:
            return
        if self.current is None or self.workspace is None:
            raise ValueError("Select a script first")
        await self.runner.start(self.workspace.scripts / self.current.name, self.current.text, self.settings)

    async def toggle_pause(self):
        if self.closing:
            return
        if self.runner.state == "paused":
            await self.runner.resume()
        elif self.runner.state == "running":
            await self.runner.pause()

    async def stop(self):
        if not self.closing:
            await self.runner.stop()

    async def close(self):
        self.begin_close()
        try:
            await self.runner.close()
        finally:
            await self.sounds.close()