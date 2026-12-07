# Rabbit App

Python script editor and desktop automation app, using Flut. Menus and dialogs follow Rocky's compact desktop style.

## Run

From the repository root, with Flut and the bot's dependencies available in the runtime:

```text
.venv/bin/python rabbit-app-python/app.py
```

The source launcher uses the adjacent bot project without installing it. An installed app runs with `rabbit-app` or `python -m rabbit_app`.

## Storage

At startup, the app uses the first existing `.rabbit` directory in this order: home, the application's source project root, then the current working directory. If none exists, choose a storage folder. Rabbit creates or reuses `.rabbit` inside it; the dialog shows the resulting path.

Python scripts are plain `.py` files in `.rabbit/scripts`. Interpreter and hotkey settings are stored in `.rabbit/settings.json`. Unsaved edits remain in memory when switching scripts; Save and Save All write them to disk. Closing the app saves pending edits and stops the active run.

## Editor and Tools

- Select, create, save, refresh, or delete scripts from the sidebar and File menu.
- Edit with native text selection, clipboard shortcuts, undo/redo, and a selectable output panel. Custom selection, indentation, and find controls require Flut's selection accessor; Replace All works without it.
- Start, Pause/Resume, and End use the same controller from buttons, menus, or configurable hotkeys. Defaults are F7, F6, and F8.
- Settings can record shortcuts and optionally select another Python executable. The default is the app's own Python; an override must have the bot's dependencies available.
- Tools > Windows lists window titles, bundle IDs, and PIDs, with copy actions for identifiers and Python selectors.
- Tools > Cursor shows live coordinates and a selectable, timestamped log of ID/hash changes, newest first, retaining 200 entries. Space freezes the display and logging; copied positions include the chosen normalized/native coordinate mode.

On Windows, Tools > Cursor reads both the resource ID and image hash. An unavailable ID shows `0`, with no ID-to-image fallback; custom cursors can still have a hash. Record hashes on the target OS instead of reusing macOS or legacy Windows constants. The separate `mouse_get_cursor()` script API retains its legacy nonzero-ID-or-hash behavior.

Operational bot failures now warn and return unavailable results rather than stopping a script. Missing hashes show `-` in the cursor log; unavailable positions clear the live position until a later sample recovers. Script callers must check `None` from geometry/screenshot queries before unpacking them. Validation errors and cancellation remain explicit, so End still stops automation.

Scripts execute in subprocesses. Pause is cooperative through Rabbit calls; End requests cancellation and terminates an unresponsive run after a timeout. This is process isolation, not a sandbox. macOS may require permission for desktop automation and global hotkeys.

## Structure

`workspace.py`, `controller.py`, `execution.py`, `hotkeys.py`, and `inspection.py` contain non-UI behavior. `ui/` contains Flut views and the shared dialog shell. `worker.py` runs script snapshots using the selected Python. Tests are local to this project.