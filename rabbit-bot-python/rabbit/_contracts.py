from dataclasses import dataclass
import math
import sys


class RabbitError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Screen:
    width: int
    height: int
    pixel_width: int
    pixel_height: int


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    rgba: bytes


@dataclass(frozen=True)
class KeyChord:
    key: str
    shift: bool = False
    control: bool = False
    alt: bool = False
    meta: bool = False


def text(value: object, name: str = "text") -> str:
    if not isinstance(value, str):
        raise RabbitError("invalid_argument", f"{name} must be a string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise RabbitError("invalid_argument", f"{name} must contain valid Unicode") from error
    return value


def number(value: object, name: str, minimum: float, maximum: float) -> float:
    if type(value) not in (int, float):
        raise RabbitError("invalid_argument", f"{name} must be a number")
    try:
        result = float(value)
    except (OverflowError, ValueError) as error:
        raise RabbitError("invalid_argument", f"{name} is out of range") from error
    if not math.isfinite(result) or result < minimum or result > maximum:
        raise RabbitError("invalid_argument", f"{name} is out of range")
    return result


def integer(value: object, name: str, minimum: int, maximum: int) -> int:
    result = number(value, name, minimum, maximum)
    if not result.is_integer():
        raise RabbitError("invalid_argument", f"{name} must be an integer")
    return int(result)


def key_chord(value: object, platform: str = sys.platform) -> KeyChord:
    key = text(value, "key")
    if not key:
        raise RabbitError("invalid_argument", "A key is required")
    modifiers = {"shift": False, "control": False, "alt": False, "meta": False}
    aliases = {
        "ctrl": "control", "control": "control", "shift": "shift",
        "alt": "alt", "option": "alt", "meta": "meta", "cmd": "meta",
        "command": "meta", "win": "meta",
        "primary": "control" if platform == "win32" else "meta",
    }
    while "+" in key and len(key) > 1:
        modifier, rest = key.split("+", 1)
        if modifier.lower() not in aliases or not rest:
            raise RabbitError("invalid_argument", f"Unknown key combination: {value}")
        modifiers[aliases[modifier.lower()]] = True
        key = rest
    return KeyChord(key, **modifiers)