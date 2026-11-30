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

Normalized logical coordinates are the default; `coordinate_mode('native')` selects native pixels. This version supports the primary display only. Global hotkeys, Windows cursor hashes, and PID window selectors are unsupported.

## Cursor Information

| Async method | Windows | macOS |
| --- | --- | --- |
| `mouse_get_cursor_id()` | OS cursor resource ID; custom cursors may have none | Unsupported |
| `mouse_get_cursor_hash()` | Not implemented | Unsigned 32-bit cursor-image fingerprint |
| `mouse_get_cursor()` | Alias for `mouse_get_cursor_id()` | Unsupported; does not fall back to hashing |

Use `capability('cursor_id')` and `capability('cursor_hash')` to select the implemented operation. IDs and hashes are not interchangeable. A missing resource ID or cursor image rejects with `error.code === 'unsupported'`; zero is a valid hash.

macOS hashing uses the public [NSCursor.currentSystem](https://developer.apple.com/documentation/appkit/nscursor/currentsystem) API (`currentSystemCursor` in Objective-C), introduced in macOS 10.6 and deprecated in macOS 27.0, not marked unavailable. It reads the system cursor, not just Rabbit's own cursor. Cursors drawn inside an application's rendered content are not exposed by this API.

The format matches Python: CRC-32 over little-endian pixel width/height (`uint32` each), hotspot x/y in points (`float64` each), then sRGB premultiplied RGBA8 pixels in CoreGraphics bitmap order. Hashing is independent of `coordinate_mode()`. Record new values when the cursor appearance changes, including resolution, theme, or animation; old Rabbit values are not compatible. A hash is not a collision-free identity.

## Native Boundaries

Windows uses Win32 APIs with explicit Win64 structure buffers. macOS uses public C APIs and Cocoa structure-return handling through `NSInvocation`; geometry arguments use the checked arm64 homogeneous floating-point aggregate ABI. No foreign-thread callbacks enter JavaScript.

macOS capture uses the legacy synchronous CoreGraphics entry point. Its availability must be verified on the target OS; failures are explicit, with no external screenshot command or substitute dependency.

Native calls are synchronous inside the async controller and can temporarily block the event loop. Use a worker or child process when the host must remain responsive during a native call. Pause/cancel take effect at checkpoints; they do not roll back completed actions.