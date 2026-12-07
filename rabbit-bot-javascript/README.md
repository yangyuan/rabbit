# Rabbit Bot for JavaScript

Async desktop automation for Windows x64 and macOS arm64, using built-in `node:ffi`. Sharp is the only third-party runtime dependency. Python, Koffi, custom addons, and code generation are not required.

## Runtime

Use a Node.js build that provides the documented `node:ffi` API, including `DynamicLibrary`, `getFunction()`, and raw-memory helpers. An older Node.js installation is not sufficient. The package checks this at import and reports a clear error if the built-in module is missing or disabled. When Node's permission model is enabled, FFI additionally requires `--allow-ffi`.

## Source Examples

With Sharp available to Node's normal module resolution, run directly from the repository root without installing this package:

```text
node rabbit-bot-javascript/examples/basic.js
```

Open a blank text document on the primary display. The example gives you five seconds to focus it, then types text, presses Enter, and moves and double-clicks inside the focused window. It uses the public API directly, with no command-line options.

## API

```javascript
const rabbit = require('rabbit-bot');

async function main() {
  console.log(await rabbit.screen());
  console.log(await rabbit.permissions());
  await rabbit.sleep(3000);
  await rabbit.press('Primary+A');
  await rabbit.input('Hello Rabbit!\n');
}

main().catch(console.error);
```

Desktop methods and `sleep()` return promises. `log()`, `capability()`, `coordinate_mode()`, `pause()`, `resume()`, `cancel()`, and `reset()` are synchronous. `new Rabbit()` provides an independent context.

The API matches the Python package: keyboard input, pointer actions, screen geometry, RGBA screenshots, color lookup, window references, permission checks, and cooperative execution controls. Multiple results are arrays; screenshot bytes are a `Buffer`. Errors expose a category through `error.code`.

Window operations use a consistent prefix:

- `window_list()` returns `{ id, title, pid, bundle_id }` records for top-level application windows exposed by the OS, across displays. `bundle_id` is the macOS application identifier, or `null` when unavailable or on Windows. Untitled or unavailable titles are empty strings; macOS omits applications without accessible windows.
- `window_find(title = '', class_name = '', bundle_id = '')` matches the supplied selectors exactly and returns the first match, or zero. At least one selector is required. `class_name` is Windows-only; `bundle_id` is macOS-only. `window_focused()` gets the focused window.
- `window_rect(id)` reads `(x, y, width, height)`; `window_release(id)` releases a reference. Listed IDs work with both operations, subject to the primary-display geometry limit.

```javascript
for (const window of await rabbit.window_list()) {
  console.log(window.id, window.pid, window.title, window.bundle_id);
  await rabbit.window_release(window.id);
}
```

On macOS, `await rabbit.window_find('', '', 'com.apple.TextEdit')` finds a TextEdit window without relying on its PID. Add a title to narrow the match: `await rabbit.window_find('notes.txt', '', 'com.apple.TextEdit')`. A bundle ID identifies an application, not a unique window.

`press()` handles named keys, printable symbols, and chords. `Primary` means Control on Windows and Command on macOS. Unicode text belongs in `input()`; raw OS keycodes remain an explicit advanced option.

`findcolor(rgb, x, y, width, height, tolerance, adaptive = false)` returns the match nearest the search area's center, or `[-1, -1]`. Set `adaptive` to `true` for brightness-normalized RGB matching with one non-black reference color and a dark-pixel cutoff derived from the search area. Tolerance ranges from 0 to 1.

Normalized logical coordinates are the default; `coordinate_mode('native')` selects native pixels. This version supports the primary display only. Global hotkeys and PID window selectors are unsupported.

## Operational Failures

Desktop/OS failures do not terminate the script. At the public API boundary Rabbit prints a warning and resolves with the default below. This includes `platform_error`, `permission_denied`, `unsupported`, `stale_window`, `timeout`, and recognized Node system/FFI failures. Internal work and cleanup unwind first; failed geometry reads never become fake coordinates used by subsequent internal mouse operations.

| API | Result when the operation is unavailable or fails |
| --- | --- |
| `mouse_get_cursor_hash()`, `mouse_get_cursor()` | `null` (zero remains a valid hash) |
| `mouse_get_cursor_id()` | `0` |
| `screen()`, `dimensions()`, `position()`, `window_rect()`, `screenshot()` | `null`; check before destructuring |
| `findcolor()` | `[-1, -1]`, the existing no-match result |
| `window_find()`, `window_focused()` | `0`, the existing not-found result |
| `window_list()` | An empty array |
| `permissions()` | `[false, false, false]` |
| Input/mouse actions, `keep_awake()`, `window_release()`, other void operations | `undefined`; stop the failed operation without retrying it |

Check `bounds !== null` before destructuring the result of `await rabbit.window_rect(window)`, and check window lookup results before using a reference. Use **strict** equality for cursor comparisons (`hash === expected`): an unavailable hash then never equals a valid numeric hash. Failed calls do not return stale cached data; subsequent calls make fresh attempts.

Warnings use `console.warn` (stderr), at most once every five seconds per context, API, and error category. The message includes available native error details; Windows cursor drawing failures include the `DrawIconEx` error code captured before cleanup.

Invalid arguments, unexpected programming errors, and cancellation still reject. Stop/cancel remains effective. Partially completed input/click operations cannot be undone and are not automatically retried, avoiding duplicated input. An unavailable result is not proof of success, and code that ignores it can still fail in the caller.

## Keeping the Computer Awake

`keep_awake(enabled = true, display = true)` is an ordinary async method on both Windows and macOS. No callback scope, background loop, or capability check is required.

- `await rabbit.keep_awake()` prevents automatic system **and display** sleep, suitable for visual automation.
- `await rabbit.keep_awake(true, false)` prevents automatic system sleep but allows the display to turn off.
- `await rabbit.keep_awake(false)` releases this context's request. It does not force sleep or change power settings.

Each `new Rabbit()` context owns its request independently. Repeated calls with the same settings are no-ops; changing `display` replaces the existing request rather than stacking requests. A failed acquisition leaves the previous request intact. Arguments must be booleans.

The request remains active while paused. Disabling bypasses the desktop-operation queue and works even while paused or cancelled. `cancel()` and an idle `reset()` release the request; an acquisition already in progress is released when it completes. The OS also removes the request on process exit. In a long-running host, disable explicitly when the work is finished (optionally in a `finally` block).

Windows uses `PowerCreateRequest` / `PowerSetRequest` with an owned handle, not thread-local execution state. macOS uses IOKit idle-system/display-sleep assertions. Native failures warn without terminating the script. A failed release of the active request keeps it available for a later disable/reset attempt; cancellation still takes effect.

This prevents **idle sleep**, not manual sleep, lid-close sleep, screen locking, shutdown, or game AFK detection. It does not simulate user input or guarantee that an already-off display will wake. OS power policies can override requests, including Modern Standby limits on Windows battery power. Screenshots and game rendering may be unreliable with the display off; leave `display=true` for visual automation.

## Cursor Information

| Async method | Windows | macOS |
| --- | --- | --- |
| `mouse_get_cursor_id()` | OS cursor resource ID, or `0` when unavailable; no fallback | `0` (no Windows resource IDs) |
| `mouse_get_cursor_hash()` | Unsigned 32-bit cursor-image fingerprint, or `null` | Unsigned 32-bit cursor-image fingerprint, or `null` |
| `mouse_get_cursor()` | Nonzero resource ID, otherwise the image hash (legacy behavior); `null` on failure | Warns and returns `null`; use `mouse_get_cursor_hash()` |

Use `capability('cursor_id')` and `capability('cursor_hash')` to select the implemented operation. IDs and hashes are different identifiers. `mouse_get_cursor_id()` returns `0` when Windows exposes no handle or resource ID, or its cursor/resource lookup fails; it never falls back to reading an image. Normal argument validation and pause/cancellation handling still apply. An unavailable cursor image produces a warning and `null`, never a fabricated hash; zero is a valid hash.

Windows hashing uses `GetCursorInfo`, `CopyImage`, `GetIconInfo`, and `DrawIconEx`, including custom color and monochrome cursors without resource IDs. Each sample owns a private cursor copy for its metadata and both rendering passes, then releases it with `DestroyCursor`; the game's cursor is never destroyed. If the source handle becomes invalid during copying, acquisition makes at most three attempts, each reading a fresh handle. Other failures are not retried. Non-null handles are inspected even if the OS cursor is hidden, matching legacy Rabbit. Cursors drawn entirely inside a game's rendering without an exposed OS handle cannot be read by these APIs.

The cursor DIB is accessed through a writable, zero-copy memory view so hashing sees the pixels actually drawn by GDI. Re-record JavaScript Windows hashes collected with the previous copied-buffer implementation; the Python hash format is unchanged.

The Windows hash format matches Python: CRC-32 over little-endian width/height (`uint32` each), hotspot x/y in native pixels (`float64` each), then top-down RGBA8 renderings on opaque black followed by opaque white, with alpha normalized to 255. Both backgrounds retain transparency and monochrome inversion without hashing desktop content. Record new Windows hashes: this format differs from legacy Rabbit and from macOS; do not reuse their constants.

macOS hashing uses the public [NSCursor.currentSystem](https://developer.apple.com/documentation/appkit/nscursor/currentsystem) API (`currentSystemCursor` in Objective-C), introduced in macOS 10.6 and deprecated in macOS 27.0, not marked unavailable. It reads the system cursor, not just Rabbit's own cursor. Cursors drawn inside an application's rendered content are not exposed by this API.

On macOS, the format matches Python: CRC-32 over little-endian pixel width/height (`uint32` each), hotspot x/y in points (`float64` each), then sRGB premultiplied RGBA8 pixels in CoreGraphics bitmap order. On both platforms hashing is independent of `coordinate_mode()`. Record new values when the cursor appearance changes, including resolution, theme, or animation; old Rabbit values are not compatible. A hash is not a collision-free identity.

## Native Boundaries

Windows uses Win32 APIs with explicit Win64 structure buffers. macOS uses public C APIs and Cocoa structure-return handling through `NSInvocation`; geometry arguments use the checked arm64 homogeneous floating-point aggregate ABI. No foreign-thread callbacks enter JavaScript.

macOS capture uses the legacy synchronous CoreGraphics entry point. Its availability must be verified on the target OS; failed screenshot calls warn and return `null`, with no external screenshot command or substitute dependency.

Native calls are synchronous inside the async controller and can temporarily block the event loop. Use a worker or child process when the host must remain responsive during a native call. Pause/cancel take effect at checkpoints; they do not roll back completed actions.