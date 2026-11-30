from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_SUFFIXES = (".py",)


def discover_workspace(home: Path | None = None, project_root: Path | None = None, cwd: Path | None = None) -> Path | None:
    locations = (
        Path.home() if home is None else Path(home),
        PROJECT_ROOT if project_root is None else Path(project_root),
        Path.cwd() if cwd is None else Path(cwd),
    )
    for location in locations:
        candidate = location / ".rabbit"
        if candidate.is_dir():
            return candidate.resolve()
    return None


def browse_directories(location: str) -> tuple[str, list[tuple[str, str]]]:
    path = Path(location).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("The selected folder does not exist")
    directories = []
    for child in path.iterdir():
        try:
            if child.is_dir():
                directories.append((child.name, str(child)))
        except OSError:
            continue
    return str(path), sorted(directories, key=lambda item: item[0].casefold())


@dataclass(frozen=True)
class Script:
    name: str
    path: Path


class Workspace:
    def __init__(self, root: Path, create: bool = False):
        root = Path(root).expanduser()
        if root.name != ".rabbit":
            raise ValueError("Rabbit data must be stored in a .rabbit directory")
        if create:
            root.mkdir(parents=True, exist_ok=True)
        if not root.is_dir():
            raise ValueError("The selected workspace does not exist")
        self.root = root.resolve()
        self.scripts = self.root / "scripts"
        if self.scripts.is_symlink():
            raise ValueError("The scripts folder must be inside the workspace")
        self.scripts.mkdir(exist_ok=True)

    @classmethod
    def choose(cls, location: str) -> "Workspace":
        path = Path(location).expanduser().resolve()
        if not path.is_dir():
            raise ValueError("Choose an existing folder")
        if path.name == ".rabbit":
            raise ValueError("Choose a storage folder, not .rabbit itself")
        return cls(path / ".rabbit", create=True)

    def _path(self, name: str) -> Path:
        if not name or name != Path(name).name or any(character in name for character in ('/', '\\', '\0')):
            raise ValueError("Script names cannot contain path separators")
        if Path(name).suffix not in SCRIPT_SUFFIXES:
            raise ValueError("Scripts must use .py")
        path = self.scripts / name
        if path.is_symlink() or path.resolve().parent != self.scripts:
            raise ValueError("Script must remain inside the workspace")
        return path

    def list_scripts(self) -> list[Script]:
        return [Script(path.name, path) for path in sorted(self.scripts.iterdir(), key=lambda path: path.name.casefold())
                if path.suffix in SCRIPT_SUFFIXES and path.is_file() and not path.is_symlink()]

    def read(self, name: str) -> str:
        return self._path(name).read_text(encoding="utf-8")

    def create(self, name: str, content: str = "") -> Script:
        path = self._path(name)
        with path.open("x", encoding="utf-8", newline="") as stream:
            stream.write(content)
        return Script(name, path)

    def save(self, name: str, content: str) -> None:
        self._write(self._path(name), content)

    @staticmethod
    def _write(path: Path, content: str) -> None:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent,
                                             prefix=f".{path.name}.", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def remove(self, name: str) -> None:
        self._path(name).unlink()

    def load_settings(self) -> dict:
        path = self.root / "settings.json"
        if not path.exists():
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Workspace settings must be a JSON object")
        return value

    def save_settings(self, settings: dict) -> None:
        self._write(self.root / "settings.json", json.dumps(settings, indent=2) + "\n")