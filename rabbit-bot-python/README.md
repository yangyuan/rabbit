# Rabbit Bot for Python

Async desktop automation for Windows x64 and macOS, using Python's built-in `ctypes`. Pillow is the only third-party runtime dependency. There is no Rabbit-owned native extension, code generator, or compiler requirement.

## Source Examples

With Python 3.10+ and Pillow available in the runtime, run the example from the repository root without installing this package:

```text
.venv/bin/python rabbit-bot-python/examples/basic.py
```

Open a blank text document on the primary display. The example gives you five seconds to focus it, then types text, presses Enter, and moves and double-clicks inside the focused window. It uses the public API directly, with no command-line options.

## API

```python
import asyncio
import rabbit

async def main():
    print(await rabbit.screen())
    print(await rabbit.permissions())
    await rabbit.sleep(3000)
    await rabbit.press("Primary+A")
    await rabbit.input("Hello Rabbit!\n")

asyncio.run(main())
```

Desktop operations and `sleep()` are async. `log()`, `capability()`, `coordinate_mode()`, `pause()`, `resume()`, `cancel()`, and `reset()` are synchronous. Module functions use a default context; `Rabbit()` creates an independent context.

- `press(key)` accepts named keys such as `F12`, printable symbols such as `}`, and chords such as `Ctrl+Shift+}` or `Primary+A`. `Primary` maps to Control on Windows and Command on macOS.
- `input(text)` inserts Unicode text. `keyboard_press_native(code)` accepts OS keycodes; `keyboard_press_vkey(code)` is Windows-only.
- `moveto(x, y)`, `position()`, `click(button="left")`, `doubleclick()`, `rightclick()`, and `scroll(vertical, horizontal=0)` provide pointer actions.
- `screen()` returns logical width/height and pixel width/height. `dimensions()` uses the current mode. `screenshot()` returns width, height, and RGBA bytes.
- `findcolor(rgb, x, y, width, height, tolerance, adaptive=False)` returns the match closest to the search region's center, or `(-1, -1)`. Tolerance ranges from 0 to 1. `adaptive=True` compares brightness-normalized RGB ratios using one non-black reference color and filters dark pixels relative to the search area's brightness.
- `window_list()` returns `{"id": reference, "title": text, "pid": process_id, "bundle_id": identifier}` records for top-level application windows exposed by the OS. `bundle_id` is the macOS application identifier, or `None` when unavailable or on Windows. Untitled or unavailable titles are empty strings. On macOS, applications without accessible windows are omitted.
- `window_find(title="", class_name="", bundle_id="")` matches the supplied selectors exactly and returns the first match, or zero. At least one selector is required. `class_name` is Windows-only; `bundle_id` is macOS-only. `window_focused()` gets the focused window, `window_rect(reference)` returns `(x, y, width, height)`, and `window_release(reference)` releases the reference.
- `permissions()` reports input, capture, and Accessibility preflight status without requesting access. `RabbitError.code` identifies failures.

Normalized logical coordinates are the default. `coordinate_mode("native")` preserves capture pixels and converts pointer/window operations consistently. Matching coordinates can be passed directly to pointer movement in the same mode.

To inspect available windows:

```python
for window in await rabbit.window_list():
    print(window["id"], window["pid"], window["title"], window["bundle_id"])
    await rabbit.window_release(window["id"])
```

On macOS, `await rabbit.window_find(bundle_id="com.apple.TextEdit")` finds a window from TextEdit without relying on its PID. Add a title when the application has multiple windows: `await rabbit.window_find("notes.txt", bundle_id="com.apple.TextEdit")`. A bundle ID identifies an application, not a unique window.

Listing is not restricted to the primary display. Geometry remains subject to the platform limits below. Listed references stay valid until released, reset, or the target window closes.

## Cursor Information

| Async method | Windows | macOS |
| --- | --- | --- |
| `mouse_get_cursor_id()` | OS cursor resource ID; custom cursors may have none | Unsupported |
| `mouse_get_cursor_hash()` | Not implemented | Unsigned 32-bit cursor-image fingerprint |
| `mouse_get_cursor()` | Alias for `mouse_get_cursor_id()` | Unsupported; does not fall back to hashing |

Use `capability("cursor_id")` and `capability("cursor_hash")` to select the implemented operation. IDs and hashes are different identifiers and must not be compared interchangeably. A missing resource ID or cursor image raises `RabbitError` with code `unsupported`; zero is a valid hash.

macOS hashing uses the public [NSCursor.currentSystem](https://developer.apple.com/documentation/appkit/nscursor/currentsystem) API (`currentSystemCursor` in Objective-C), introduced in macOS 10.6 and deprecated in macOS 27.0, not marked unavailable. It reads the system cursor, not just Rabbit's own cursor. Cursors drawn inside an application's rendered content are not exposed by this API.

Both bindings compute CRC-32 over little-endian pixel width/height (`uint32` each), hotspot x/y in points (`float64` each), then sRGB premultiplied RGBA8 pixels in CoreGraphics bitmap order. Hashing is independent of `coordinate_mode()`. Record new values when the cursor appearance changes, including resolution, theme, or animation; old Rabbit values are not compatible. A hash is not a collision-free identity.

## Limits

This version supports the primary display. Multi-monitor coordinate mapping, PID window selectors, Windows cursor hashes, and global-hotkey registration are not implemented. Capability queries report these limitations.

Pause and cancellation are cooperative. Native calls cannot be interrupted safely; cancelling a task waits for its in-flight native work before another action can start. Reset requires an idle context and releases window references.

macOS uses Quartz and Accessibility C APIs. Synchronous capture currently uses the legacy `CGDisplayCreateImage` entry point, following the reference FFI approach. If the OS removes or rejects that API, capture raises an explicit error; it does not silently launch an external screenshot command. Current-macOS capture compatibility requires real-desktop verification. Grant permissions to the process actually running the script.

The project is flat: `rabbit/`, `examples/`, `tests/`, and `pyproject.toml` live directly under this directory. Tests and fixtures are local to this package and do not send input or request permissions.