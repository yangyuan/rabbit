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

## Operational Failures

Desktop/OS failures do not terminate the script. At the public API boundary Rabbit logs a warning and returns the default below. This includes `platform_error`, `permission_denied`, `unsupported`, `stale_window`, `timeout`, and native `OSError` failures. Internal work and cleanup unwind before returning; a failed screen read is never replaced with fake coordinates and passed into a mouse action.

| API | Result when the operation is unavailable or fails |
| --- | --- |
| `mouse_get_cursor_hash()`, `mouse_get_cursor()` | `None` (zero remains a valid hash) |
| `mouse_get_cursor_id()` | `0` |
| `screen()`, `dimensions()`, `position()`, `window_rect()`, `screenshot()` | `None`; check before unpacking |
| `findcolor()` | `(-1, -1)`, the existing no-match result |
| `window_find()`, `window_focused()` | `0`, the existing not-found result |
| `window_list()` | An empty list |
| `permissions()` | `(False, False, False)` |
| Input/mouse actions, `keep_awake()`, `window_release()`, other void operations | `None`; stop the failed operation without retrying it |

For example, check `bounds is not None` before unpacking the result of `await rabbit.window_rect(window)`. Callers must also check window lookup results before using a reference. Direct cursor comparisons work unchanged: an unavailable hash does not equal an integer hash. Failed calls do not return stale cached data; subsequent calls make fresh attempts.

Warnings use Python's `rabbit` logger (stderr by default), at most once every five seconds per context, API, and error category. The message includes available native error details; Windows cursor drawing failures include the `DrawIconEx` error code captured before cleanup. No warning-to-exception filter is used.

Invalid arguments, unexpected programming errors, cancellation, `KeyboardInterrupt`, and `SystemExit` are **not** suppressed. Stop/cancel still interrupts automation. A partially completed input/click operation cannot be undone; Rabbit does not automatically retry it, avoiding duplicated input. An unavailable result is not proof of success, and code that ignores it can still fail in the caller.

## Keeping the Computer Awake

`keep_awake(enabled=True, *, display=True)` is an ordinary async method on both Windows and macOS. No `async with`, background loop, or capability check is required.

- `await rabbit.keep_awake()` prevents automatic system **and display** sleep, suitable for visual automation.
- `await rabbit.keep_awake(display=False)` prevents automatic system sleep but allows the display to turn off.
- `await rabbit.keep_awake(False)` releases this context's request. It does not force sleep or change power settings.

Each `Rabbit()` context owns its request independently. Repeated calls with the same settings are no-ops; changing `display` replaces the existing request rather than stacking requests. A failed acquisition leaves the previous request intact. Arguments must be booleans.

The request remains active while paused. Disabling bypasses the desktop-operation queue and works even while paused or cancelled. `cancel()` and an idle `reset()` release the request; an acquisition already in progress is released when its native call finishes. The OS also removes the request on process exit. In a long-running host, disable explicitly when the work is finished (optionally in a `finally` block).

Windows uses `PowerCreateRequest` / `PowerSetRequest` with an owned handle, not thread-local execution state. macOS uses IOKit idle-system/display-sleep assertions. Native failures warn without terminating the script. A failed release of the active request keeps it available for a later disable/reset attempt; cancellation still takes effect.

This prevents **idle sleep**, not manual sleep, lid-close sleep, screen locking, shutdown, or game AFK detection. It does not simulate user input or guarantee that an already-off display will wake. OS power policies can override requests, including Modern Standby limits on Windows battery power. Screenshots and game rendering may be unreliable with the display off; leave `display=True` for visual automation.

## Cursor Information

| Async method | Windows | macOS |
| --- | --- | --- |
| `mouse_get_cursor_id()` | OS cursor resource ID, or `0` when unavailable; no fallback | `0` (no Windows resource IDs) |
| `mouse_get_cursor_hash()` | Unsigned 32-bit cursor-image fingerprint, or `None` | Unsigned 32-bit cursor-image fingerprint, or `None` |
| `mouse_get_cursor()` | Nonzero resource ID, otherwise the image hash (legacy behavior); `None` on failure | Warns and returns `None`; use `mouse_get_cursor_hash()` |

Use `capability("cursor_id")` and `capability("cursor_hash")` to select the implemented operation. IDs and hashes are different identifiers. `mouse_get_cursor_id()` returns `0` when Windows exposes no handle or resource ID, or its cursor/resource lookup fails; it never falls back to reading an image. Normal pause/cancellation handling still applies. An unavailable cursor image produces a warning and `None`, never a fabricated hash; zero is a valid hash.

Windows hashing uses `GetCursorInfo`, `CopyImage`, `GetIconInfo`, and `DrawIconEx`, including custom color and monochrome cursors without resource IDs. Each sample owns a private cursor copy for its metadata and both rendering passes, then releases it with `DestroyCursor`; the game's cursor is never destroyed. If the source handle becomes invalid during copying, acquisition makes at most three attempts, each reading a fresh handle. Other failures are not retried. Non-null handles are inspected even if the OS cursor is hidden, matching legacy Rabbit. Cursors drawn entirely inside a game's rendering without an exposed OS handle cannot be read by these APIs. This ownership fix does not change the Python hash format.

Both bindings use the same Windows hash format: CRC-32 over little-endian width/height (`uint32` each), hotspot x/y in native pixels (`float64` each), then top-down RGBA8 renderings on opaque black followed by opaque white, with alpha normalized to 255. Both backgrounds retain transparency and monochrome inversion without hashing desktop content. Record new Windows hashes: this format differs from legacy Rabbit and from macOS; do not reuse their constants.

macOS hashing uses the public [NSCursor.currentSystem](https://developer.apple.com/documentation/appkit/nscursor/currentsystem) API (`currentSystemCursor` in Objective-C), introduced in macOS 10.6 and deprecated in macOS 27.0, not marked unavailable. It reads the system cursor, not just Rabbit's own cursor. Cursors drawn inside an application's rendered content are not exposed by this API.

On macOS, both bindings compute CRC-32 over little-endian pixel width/height (`uint32` each), hotspot x/y in points (`float64` each), then sRGB premultiplied RGBA8 pixels in CoreGraphics bitmap order. On both platforms hashing is independent of `coordinate_mode()`. Record new values when the cursor appearance changes, including resolution, theme, or animation; old Rabbit values are not compatible. A hash is not a collision-free identity.

## Limits

This version supports the primary display. Multi-monitor coordinate mapping, PID window selectors, and global-hotkey registration are not implemented. Capability queries report these limitations.

Pause and cancellation are cooperative. Native calls cannot be interrupted safely; cancelling a task waits for its in-flight native work before another action can start. Reset requires an idle context and releases window references.

macOS uses Quartz and Accessibility C APIs. Synchronous capture currently uses the legacy `CGDisplayCreateImage` entry point, following the reference FFI approach. If the OS removes or rejects that API, screenshot calls warn and return `None`; Rabbit does not silently launch an external screenshot command. Current-macOS capture compatibility requires real-desktop verification. Grant permissions to the process actually running the script.

The project is flat: `rabbit/`, `examples/`, `tests/`, and `pyproject.toml` live directly under this directory. Tests and fixtures are local to this package and do not send input or request permissions.