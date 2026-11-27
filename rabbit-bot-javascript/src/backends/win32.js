'use strict';

const { RabbitError } = require('../contracts');
const { getFFI, bind, utf16 } = require('../native');

const namedKeys = {
  enter: 13, return: 13, escape: 27, esc: 27, tab: 9, space: 32, backspace: 8,
  delete: 46, insert: 45, home: 36, end: 35, pageup: 33, pagedown: 34,
  left: 37, up: 38, right: 39, down: 40, shift: 16, ctrl: 17, control: 17,
  alt: 18, option: 18, meta: 91, win: 91, cmd: 91, command: 91,
  capslock: 20, printscreen: 44, pause: 19,
};
for (let index = 1; index <= 24; index++) namedKeys[`f${index}`] = 111 + index;

let native;
function loadNative() {
  if (native) return native;
  if (process.arch !== 'x64') throw new RabbitError('unsupported', 'The Windows backend requires x64');
  const ffi = getFFI();
  const user = new ffi.DynamicLibrary('user32.dll');
  const gdi = new ffi.DynamicLibrary('gdi32.dll');
  const shcore = new ffi.DynamicLibrary('shcore.dll');
  native = {
    ffi, user, gdi, shcore,
    dpi: bind(user, 'SetThreadDpiAwarenessContext', 'int64', ['int64']),
    desktop: bind(user, 'GetDesktopWindow', 'pointer', []),
    monitorWindow: bind(user, 'MonitorFromWindow', 'pointer', ['pointer', 'uint32']),
    monitorRect: bind(user, 'MonitorFromRect', 'pointer', ['pointer', 'uint32']),
    monitorInfo: bind(user, 'GetMonitorInfoW', 'int32', ['pointer', 'pointer']),
    scale: bind(shcore, 'GetScaleFactorForMonitor', 'int32', ['pointer', 'pointer']),
    send: bind(user, 'SendInput', 'uint32', ['uint32', 'pointer', 'int32']),
    pointer: bind(user, 'GetCursorPos', 'int32', ['pointer']),
    foreground: bind(user, 'GetForegroundWindow', 'pointer', []),
    process: bind(user, 'GetWindowThreadProcessId', 'uint32', ['pointer', 'pointer']),
    layout: bind(user, 'GetKeyboardLayout', 'pointer', ['uint32']),
    keyScan: bind(user, 'VkKeyScanExW', 'int16', ['uint16', 'pointer']),
    doubleTime: bind(user, 'GetDoubleClickTime', 'uint32', []),
    findWindow: bind(user, 'FindWindowW', 'pointer', ['pointer', 'pointer']),
    enumWindows: bind(user, 'EnumWindows', 'int32', ['function', 'int64']),
    windowTextLength: bind(user, 'GetWindowTextLengthW', 'int32', ['pointer']),
    windowText: bind(user, 'GetWindowTextW', 'int32', ['pointer', 'pointer', 'int32']),
    isWindow: bind(user, 'IsWindow', 'int32', ['pointer']),
    windowRect: bind(user, 'GetWindowRect', 'int32', ['pointer', 'pointer']),
    cursor: bind(user, 'GetCursorInfo', 'int32', ['pointer']),
    icon: bind(user, 'GetIconInfoExW', 'int32', ['pointer', 'pointer']),
    getDc: bind(user, 'GetDC', 'pointer', ['pointer']),
    releaseDc: bind(user, 'ReleaseDC', 'int32', ['pointer', 'pointer']),
    createDc: bind(gdi, 'CreateCompatibleDC', 'pointer', ['pointer']),
    deleteDc: bind(gdi, 'DeleteDC', 'int32', ['pointer']),
    deleteObject: bind(gdi, 'DeleteObject', 'int32', ['pointer']),
    dib: bind(gdi, 'CreateDIBSection', 'pointer', ['pointer', 'pointer', 'uint32', 'pointer', 'pointer', 'uint32']),
    select: bind(gdi, 'SelectObject', 'pointer', ['pointer', 'pointer']),
    copy: bind(gdi, 'BitBlt', 'int32', ['pointer', 'int32', 'int32', 'int32', 'int32', 'pointer', 'int32', 'int32', 'uint32']),
    flush: bind(gdi, 'GdiFlush', 'int32', []),
  };
  return native;
}

function keyboard(key, flags = 0, scan = 0) {
  const event = Buffer.alloc(40);
  event.writeUInt32LE(1, 0);
  event.writeUInt16LE(key, 8);
  event.writeUInt16LE(scan, 10);
  event.writeUInt32LE(flags, 12);
  return event;
}

function mouse(flags, data = 0, x = 0, y = 0) {
  const event = Buffer.alloc(40);
  event.writeInt32LE(x, 8);
  event.writeInt32LE(y, 12);
  event.writeUInt32LE(data >>> 0, 16);
  event.writeUInt32LE(flags, 20);
  return event;
}

class Backend {
  constructor() { this.native = loadNative(); }

  _dpi(action) {
    const previous = this.native.dpi(-4n);
    if (!previous) throw new RabbitError('platform_error', 'Cannot establish a DPI-aware calling thread');
    try { return action(); }
    finally { this.native.dpi(previous); }
  }

  _primary() { return this.native.monitorWindow(this.native.desktop(), 1); }

  _screen() {
    const monitor = this._primary();
    const info = Buffer.alloc(40);
    info.writeUInt32LE(40);
    const factor = Buffer.alloc(4);
    if (!this.native.monitorInfo(monitor, info) || this.native.scale(monitor, factor) < 0) throw new RabbitError('platform_error', 'Cannot read primary display geometry');
    const width = info.readInt32LE(12) - info.readInt32LE(4);
    const height = info.readInt32LE(16) - info.readInt32LE(8);
    const scale = factor.readInt32LE();
    if (Math.min(width, height, scale) <= 0) throw new RabbitError('platform_error', 'Invalid primary display geometry');
    return { width: Math.round(width * 100 / scale), height: Math.round(height * 100 / scale), pixel_width: width, pixel_height: height };
  }

  screen() { return this._dpi(() => this._screen()); }
  permissions() { return [true, true, true]; }

  _send(events) {
    if (events.length && this.native.send(events.length, Buffer.concat(events), 40) !== events.length) {
      throw new RabbitError('permission_denied', 'Windows rejected input; the target may be elevated or protected');
    }
  }

  async _tap(keys) {
    try {
      this._send(keys.map(key => keyboard(key)));
      await new Promise(resolve => setTimeout(resolve, 10));
    } finally { this._send([...keys].reverse().map(key => keyboard(key, 2))); }
  }

  async press(chord) {
    const name = chord.key.toLowerCase();
    let key, modifiers = 0;
    if (Object.hasOwn(namedKeys, name)) key = namedKeys[name];
    else {
      let character = chord.key;
      if ([...character].length !== 1 || character.codePointAt(0) > 65535) throw new RabbitError('unsupported', 'Unknown physical key; use input() for Unicode text');
      if ((chord.control || chord.alt || chord.meta) && character >= 'A' && character <= 'Z') character = character.toLowerCase();
      const focused = this.native.foreground();
      const thread = focused ? this.native.process(focused, null) : 0;
      const mapping = this.native.keyScan(character.charCodeAt(0), this.native.layout(thread));
      if (mapping === -1) throw new RabbitError('unsupported', 'The active keyboard layout cannot produce this key; use input()');
      key = mapping & 255; modifiers = (mapping >> 8) & 7;
    }
    const keys = [];
    for (const [active, modifier] of [[chord.control || (modifiers & 2), 17], [chord.alt || (modifiers & 4), 18],
      [chord.shift || (modifiers & 1), 16], [chord.meta, 91]]) {
      if (active && modifier !== key) keys.push(modifier);
    }
    await this._tap([...keys, key]);
  }

  input(value) {
    const encoded = Buffer.from(value, 'utf16le');
    const events = [];
    for (let offset = 0; offset < encoded.length; offset += 2) {
      const unit = encoded.readUInt16LE(offset);
      events.push(keyboard(0, 4, unit), keyboard(0, 6, unit));
    }
    this._send(events);
  }

  press_native(code) { return this._tap([code]); }

  move(x, y) {
    this._dpi(() => {
      const display = this._screen();
      const pixelX = Math.min(display.pixel_width - 1, Math.max(0, x * display.pixel_width / display.width));
      const pixelY = Math.min(display.pixel_height - 1, Math.max(0, y * display.pixel_height / display.height));
      this._send([mouse(0x8001, 0, Math.round(pixelX * 65535 / Math.max(1, display.pixel_width - 1)),
        Math.round(pixelY * 65535 / Math.max(1, display.pixel_height - 1)))]);
    });
  }

  position() {
    return this._dpi(() => {
      const point = Buffer.alloc(8);
      if (!this.native.pointer(point)) throw new RabbitError('platform_error', 'Cannot read pointer position');
      const x = point.readInt32LE(0), y = point.readInt32LE(4);
      const rect = Buffer.alloc(16);
      [x, y, x + 1, y + 1].forEach((value, index) => rect.writeInt32LE(value, index * 4));
      if (this.native.monitorRect(rect, 0) !== this._primary()) throw new RabbitError('unsupported', 'Pointer is outside the primary display');
      const display = this._screen();
      return [x * display.width / display.pixel_width, y * display.height / display.pixel_height];
    });
  }

  async click(button, count) {
    const [down, up] = { left: [2, 4], right: [8, 16], middle: [32, 64] }[button];
    for (let index = 0; index < count; index++) {
      try { this._send([mouse(down), mouse(up)]); }
      catch (error) { this._send([mouse(up)]); throw error; }
      if (index + 1 < count) await new Promise(resolve => setTimeout(resolve, Math.min(50, this.native.doubleTime() / 2)));
    }
  }

  scroll(horizontal, vertical) {
    const events = [];
    if (vertical) events.push(mouse(0x0800, Math.round(vertical * 120)));
    if (horizontal) events.push(mouse(0x1000, Math.round(horizontal * 120)));
    this._send(events);
  }

  capture() {
    return this._dpi(() => {
      const native = this.native;
      const display = this._screen();
      const size = display.pixel_width * display.pixel_height * 4;
      if (size > 536870912) throw new RabbitError('unsupported', 'Display is too large to capture');
      let screen, memory, bitmap, previous;
      try {
        screen = native.getDc(null);
        memory = screen ? native.createDc(screen) : 0n;
        if (!screen || !memory) throw new RabbitError('platform_error', 'Cannot access the desktop for capture');
        const info = Buffer.alloc(40);
        info.writeUInt32LE(40, 0); info.writeInt32LE(display.pixel_width, 4); info.writeInt32LE(-display.pixel_height, 8);
        info.writeUInt16LE(1, 12); info.writeUInt16LE(32, 14);
        const output = Buffer.alloc(8);
        bitmap = native.dib(screen, info, 0, output, null, 0);
        const pixels = output.readBigUInt64LE();
        if (!bitmap || !pixels) throw new RabbitError('platform_error', 'Cannot allocate screen capture');
        previous = native.select(memory, bitmap);
        if (!previous || previous === 0xffffffffffffffffn || !native.copy(memory, 0, 0, display.pixel_width, display.pixel_height, screen, 0, 0, 0x40cc0020)) {
          throw new RabbitError('platform_error', 'Desktop capture failed');
        }
        native.flush();
        const rgba = native.ffi.toBuffer(pixels, size);
        for (let offset = 0; offset < size; offset += 4) {
          const blue = rgba[offset]; rgba[offset] = rgba[offset + 2]; rgba[offset + 2] = blue; rgba[offset + 3] = 255;
        }
        return { width: display.pixel_width, height: display.pixel_height, rgba };
      } finally {
        if (previous && previous !== 0xffffffffffffffffn) native.select(memory, previous);
        if (bitmap) native.deleteObject(bitmap);
        if (memory) native.deleteDc(memory);
        if (screen) native.releaseDc(null, screen);
      }
    });
  }

  _window(handle) {
    if (!handle) return null;
    const process = Buffer.alloc(4);
    if (!this.native.process(handle, process)) return null;
    return { handle, process: process.readUInt32LE() };
  }

  find_window(title, class_name, bundle_id = '') {
    if (bundle_id) throw new RabbitError('unsupported', 'Bundle ID selectors are macOS-specific');
    return this._window(this.native.findWindow(class_name ? utf16(class_name) : null, title ? utf16(title) : null));
  }

  list_windows() {
    const native = this.native;
    const windows = [];
    let failure;
    const callback = native.user.registerCallback({ return: 'int32', arguments: ['pointer', 'int64'] }, handle => {
      try {
        const window = this._window(handle);
        if (!window) return 1;
        const capacity = Math.min(32767, Math.max(0, native.windowTextLength(handle))) + 1;
        const title = Buffer.alloc(capacity * 2);
        const length = native.windowText(handle, title, capacity);
        if (this._window(handle)?.process === window.process) {
          windows.push({ window, title: title.toString('utf16le', 0, Math.max(0, length) * 2), pid: window.process });
        }
        return 1;
      } catch (error) {
        failure = error;
        return 0;
      }
    });
    try {
      const succeeded = native.enumWindows(callback, 0);
      if (failure) throw failure;
      if (!succeeded) throw new RabbitError('platform_error', 'Cannot enumerate desktop windows');
      return windows;
    } finally {
      native.user.unregisterCallback(callback);
    }
  }

  focused_window() { return this._window(this.native.foreground()); }

  window_rect(window) {
    if (!this.native.isWindow(window.handle) || this._window(window.handle)?.process !== window.process) throw new RabbitError('stale_window', 'Window no longer exists');
    return this._dpi(() => {
      if (this.native.monitorWindow(window.handle, 0) !== this._primary()) throw new RabbitError('unsupported', 'Window is outside the primary display');
      const rect = Buffer.alloc(16);
      if (!this.native.windowRect(window.handle, rect)) throw new RabbitError('stale_window', 'Cannot read window geometry');
      const display = this._screen();
      const scaleX = display.width / display.pixel_width, scaleY = display.height / display.pixel_height;
      return [rect.readInt32LE(0) * scaleX, rect.readInt32LE(4) * scaleY,
        (rect.readInt32LE(8) - rect.readInt32LE(0)) * scaleX, (rect.readInt32LE(12) - rect.readInt32LE(4)) * scaleY];
    });
  }

  cursor_id() {
    const cursor = Buffer.alloc(24); cursor.writeUInt32LE(24);
    const icon = Buffer.alloc(1080); icon.writeUInt32LE(1080);
    if (!this.native.cursor(cursor) || !this.native.icon(cursor.readBigUInt64LE(8), icon)) throw new RabbitError('platform_error', 'Cannot inspect the cursor');
    const mask = icon.readBigUInt64LE(16), color = icon.readBigUInt64LE(24);
    if (mask) this.native.deleteObject(mask);
    if (color) this.native.deleteObject(color);
    const identifier = icon.readUInt16LE(32);
    if (!identifier) throw new RabbitError('unsupported', 'The cursor has no resource identifier');
    return identifier;
  }
}

module.exports = { Backend, keyboard, mouse };