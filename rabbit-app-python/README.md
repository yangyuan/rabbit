# Rabbit App

Python script editor and desktop automation app for Windows and macOS.

## Run

From the repository root, with the app's dependencies installed:

```text
python rabbit-app-python/app.py
```

After installation, launch with `rabbit-app` or `python -m rabbit_app`.

## Storage

At startup, the app uses the first existing `.rabbit` directory in this order: home, the application's source project root, then the current working directory. If none exists, choose a storage folder. Rabbit creates or reuses `.rabbit` inside it; the dialog shows the resulting path.

Python scripts are plain `.py` files in `.rabbit/scripts`. Interpreter and hotkey settings are stored in `.rabbit/settings.json`. Unsaved edits remain in memory when switching scripts; Save and Save All write them to disk. Closing the app saves pending edits and stops the active run.

## Editor and Tools

- Select, create, save, refresh, or delete scripts from the sidebar and File menu.
- Edit with text selection, clipboard shortcuts, undo/redo, and a selectable output panel.
- Start, Pause/Resume, and End are available from buttons, menus, or configurable hotkeys. Defaults are F7, F6, and F8.
- Short sounds indicate when a script starts and ends, on both Windows and macOS.
- Settings can record shortcuts and optionally select another Python executable. The default is the app's own Python; an override must have the bot's dependencies available.
- Tools > Windows lists window titles, bundle IDs, and PIDs, with copy actions for identifiers and Python selectors.
- Tools > Cursor shows live coordinates and a selectable, timestamped log of ID/hash changes, newest first, retaining 200 entries. Space freezes the display and logging; copied positions include the chosen normalized/native coordinate mode.

Unavailable cursor values show `-`, or `0` for a Windows cursor ID. Record cursor hashes on the computer where the script will run; values from another OS or older Rabbit version may differ.

Pause takes effect at the next Rabbit operation. End stops the script, including an unresponsive run. Only run scripts you trust. macOS may require permission for desktop automation and global hotkeys.

For script API usage, see [Rabbit Bot for Python](../rabbit-bot-python/README.md).