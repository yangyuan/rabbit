'use strict';

const path = require('node:path');
const { crc32 } = require('node:zlib');
const { RabbitError } = require('../contracts');
const { getFFI, bind } = require('../native');
const { PowerRequest } = require('../power');

const namedKeys = {
  enter: 0x24, return: 0x24, tab: 0x30, space: 0x31, backspace: 0x33, escape: 0x35, esc: 0x35,
  meta: 0x37, cmd: 0x37, command: 0x37, win: 0x37, shift: 0x38, capslock: 0x39,
  alt: 0x3a, option: 0x3a, ctrl: 0x3b, control: 0x3b, delete: 0x75, home: 0x73, end: 0x77,
  pageup: 0x74, pagedown: 0x79, left: 0x7b, right: 0x7c, down: 0x7d, up: 0x7e,
};
[0x7a, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6d,
  0x67, 0x6f, 0x69, 0x6b, 0x71, 0x6a, 0x40, 0x4f, 0x50, 0x5a]
  .forEach((code, index) => { namedKeys[`f${index + 1}`] = code; });

let native;
function loadNative() {
  if (native) return native;
  if (process.arch !== 'arm64') throw new RabbitError('unsupported', 'The macOS node:ffi backend currently requires arm64');
  const ffi = getFFI();
  const framework = name => new ffi.DynamicLibrary(path.join(path.sep, 'System', 'Library', 'Frameworks', `${name}.framework`, name));
  const cg = framework('CoreGraphics'), cf = framework('CoreFoundation'), ax = framework('ApplicationServices');
  const carbon = framework('Carbon'), appkit = framework('AppKit'), iokit = framework('IOKit');
  const objcPath = path.join(path.sep, 'usr', 'lib', 'libobjc.A.dylib');
  const objc = new ffi.DynamicLibrary(objcPath);
  const geometricalCheck = bind(cg, 'CGRectGetMaxY', 'float64', ['float64', 'float64', 'float64', 'float64']);
  if (geometricalCheck(2, 3, 5, 7) !== 10) throw new RabbitError('unsupported', 'The runtime does not match the arm64 geometry ABI');
  const api = {
    ffi, cg, cf, ax, carbon, appkit, iokit, objc, objcPath,
    messageCache: new Map(), selectors: new Map(),
    retain: bind(cf, 'CFRetain', 'pointer', ['pointer']),
    release: bind(cf, 'CFRelease', 'void', ['pointer']),
    typeId: bind(cf, 'CFGetTypeID', 'uint64', ['pointer']),
    arrayType: bind(cf, 'CFArrayGetTypeID', 'uint64', []),
    stringType: bind(cf, 'CFStringGetTypeID', 'uint64', []),
    arrayCount: bind(cf, 'CFArrayGetCount', 'int64', ['pointer']),
    arrayAt: bind(cf, 'CFArrayGetValueAtIndex', 'pointer', ['pointer', 'int64']),
    dictionaryValue: bind(cf, 'CFDictionaryGetValue', 'pointer', ['pointer', 'pointer']),
    numberValue: bind(cf, 'CFNumberGetValue', 'uint8', ['pointer', 'int32', 'pointer']),
    stringCreate: bind(cf, 'CFStringCreateWithCString', 'pointer', ['pointer', 'string', 'uint32']),
    powerCreate: bind(iokit, 'IOPMAssertionCreateWithName', 'int32', ['pointer', 'uint32', 'pointer', 'pointer']),
    powerRelease: bind(iokit, 'IOPMAssertionRelease', 'int32', ['uint32']),
    stringCompare: bind(cf, 'CFStringCompare', 'int64', ['pointer', 'pointer', 'uint64']),
    stringLength: bind(cf, 'CFStringGetLength', 'int64', ['pointer']),
    stringCapacity: bind(cf, 'CFStringGetMaximumSizeForEncoding', 'int64', ['int64', 'uint32']),
    stringCopy: bind(cf, 'CFStringGetCString', 'uint8', ['pointer', 'pointer', 'int64', 'uint32']),
    dataBytes: bind(cf, 'CFDataGetBytePtr', 'pointer', ['pointer']),
    display: bind(cg, 'CGMainDisplayID', 'uint32', []),
    mode: bind(cg, 'CGDisplayCopyDisplayMode', 'pointer', ['uint32']),
    pixelWidth: bind(cg, 'CGDisplayModeGetPixelWidth', 'uint64', ['pointer']),
    pixelHeight: bind(cg, 'CGDisplayModeGetPixelHeight', 'uint64', ['pointer']),
    inputAccess: bind(cg, 'CGPreflightPostEventAccess', 'uint8', []),
    captureAccess: bind(cg, 'CGPreflightScreenCaptureAccess', 'uint8', []),
    axAccess: bind(ax, 'AXIsProcessTrusted', 'uint8', []),
    mouseEvent: bind(cg, 'CGEventCreateMouseEvent', 'pointer', ['pointer', 'uint32', 'float64', 'float64', 'uint32']),
    keyEvent: bind(cg, 'CGEventCreateKeyboardEvent', 'pointer', ['pointer', 'uint16', 'uint8']),
    post: bind(cg, 'CGEventPost', 'void', ['uint32', 'pointer']),
    flags: bind(cg, 'CGEventSetFlags', 'void', ['pointer', 'uint64']),
    field: bind(cg, 'CGEventSetIntegerValueField', 'void', ['pointer', 'uint32', 'int64']),
    text: bind(cg, 'CGEventKeyboardSetUnicodeString', 'void', ['pointer', 'uint64', 'pointer']),
    scrollEvent: bind(cg, 'CGEventCreateScrollWheelEvent2', 'pointer', ['pointer', 'uint32', 'uint32', 'int32', 'int32', 'int32']),
    imageWidth: bind(cg, 'CGImageGetWidth', 'uint64', ['pointer']),
    imageHeight: bind(cg, 'CGImageGetHeight', 'uint64', ['pointer']),
    colorSpace: bind(cg, 'CGColorSpaceCreateWithName', 'pointer', ['pointer']),
    bitmap: bind(cg, 'CGBitmapContextCreate', 'pointer', ['pointer', 'uint64', 'uint64', 'uint64', 'uint64', 'pointer', 'uint32']),
    drawImage: bind(cg, 'CGContextDrawImage', 'void', ['pointer', 'float64', 'float64', 'float64', 'float64', 'pointer']),
    windowInfo: bind(cg, 'CGWindowListCopyWindowInfo', 'pointer', ['uint32', 'uint32']),
    axApplication: bind(ax, 'AXUIElementCreateApplication', 'pointer', ['int32']),
    axTimeout: bind(ax, 'AXUIElementSetMessagingTimeout', 'int32', ['pointer', 'float32']),
    axAttribute: bind(ax, 'AXUIElementCopyAttributeValue', 'int32', ['pointer', 'pointer', 'pointer']),
    axValue: bind(ax, 'AXValueGetValue', 'uint8', ['pointer', 'uint32', 'pointer']),
    axValueType: bind(ax, 'AXValueGetTypeID', 'uint64', []),
    layoutSource: bind(carbon, 'TISCopyCurrentKeyboardLayoutInputSource', 'pointer', []),
    layoutProperty: bind(carbon, 'TISGetInputSourceProperty', 'pointer', ['pointer', 'pointer']),
    keyboardType: bind(carbon, 'LMGetKbdType', 'uint8', []),
    translate: bind(carbon, 'UCKeyTranslate', 'int32', ['pointer', 'uint16', 'uint16', 'uint32', 'uint32', 'uint32', 'pointer', 'uint32', 'pointer', 'pointer']),
    getClass: bind(objc, 'objc_getClass', 'pointer', ['string']),
    selector: bind(objc, 'sel_registerName', 'pointer', ['string']),
    poolPush: bind(objc, 'objc_autoreleasePoolPush', 'pointer', []),
    poolPop: bind(objc, 'objc_autoreleasePoolPop', 'void', ['pointer']),
  };
  api.srgb = ffi.getUint64(cg.getSymbol('kCGColorSpaceSRGB'));
  api.ownerPid = ffi.getUint64(cg.getSymbol('kCGWindowOwnerPID'));
  api.layoutKey = ffi.getUint64(carbon.getSymbol('kTISPropertyUnicodeKeyLayoutData'));
  try { api.capture = bind(cg, 'CGDisplayCreateImage', 'pointer', ['uint32']); }
  catch { api.capture = null; }
  api.finalizer = new FinalizationRegistry(pointer => api.release(pointer));
  native = api;
  return api;
}

class Backend {
  constructor() { this.native = loadNative(); }

  _owned(pointer, action) {
    try { return action(pointer); }
    finally { if (pointer) this.native.release(pointer); }
  }

  _string(value, action) {
    const pointer = this.native.stringCreate(null, value, 0x08000100);
    if (!pointer) throw new RabbitError('platform_error', 'Cannot allocate a native string');
    return this._owned(pointer, action);
  }

  _pool(action) {
    const token = this.native.poolPush();
    try { return action(); }
    finally { this.native.poolPop(token); }
  }

  _message(result, receiver, selector, arguments_ = []) {
    const native = this.native;
    const types = arguments_.map(item => item[0]);
    const key = JSON.stringify([result, types]);
    if (!native.messageCache.has(key)) {
      const library = new native.ffi.DynamicLibrary(native.objcPath);
      const call = bind(library, 'objc_msgSend', result, ['pointer', 'pointer', ...types]);
      native.messageCache.set(key, { library, call });
    }
    if (!native.selectors.has(selector)) native.selectors.set(selector, native.selector(selector));
    return native.messageCache.get(key).call(receiver, native.selectors.get(selector), ...arguments_.map(item => item[1]));
  }

  _structure(receiver, selector, length) {
    const native = this.native;
    const selected = native.selector(selector);
    const signature = this._message('pointer', receiver, 'methodSignatureForSelector:', [['pointer', selected]]);
    if (!signature || Number(this._message('uint64', signature, 'methodReturnLength')) !== length) {
      throw new RabbitError('unsupported', 'Unexpected Cocoa structure layout');
    }
    const invocation = this._message('pointer', native.getClass('NSInvocation'), 'invocationWithMethodSignature:', [['pointer', signature]]);
    this._message('void', invocation, 'setTarget:', [['pointer', receiver]]);
    this._message('void', invocation, 'setSelector:', [['pointer', selected]]);
    this._message('void', invocation, 'invoke');
    const result = Buffer.alloc(length);
    this._message('void', invocation, 'getReturnValue:', [['pointer', result]]);
    return result;
  }

  screen() {
    return this._pool(() => {
      const native = this.native;
      const display = native.display();
      const screens = this._message('pointer', native.getClass('NSScreen'), 'screens');
      const count = Number(this._message('uint64', screens, 'count'));
      return this._string('NSScreenNumber', key => {
        for (let index = 0; index < count; index++) {
          const screen = this._message('pointer', screens, 'objectAtIndex:', [['uint64', index]]);
          const description = this._message('pointer', screen, 'deviceDescription');
          const number = this._message('pointer', description, 'objectForKey:', [['pointer', key]]);
          if (this._message('uint32', number, 'unsignedIntValue') !== display) continue;
          const frame = this._structure(screen, 'frame', 32);
          return this._owned(native.mode(display), mode => {
            if (!mode) throw new RabbitError('platform_error', 'Cannot read primary display geometry');
            return { width: Math.round(frame.readDoubleLE(16)), height: Math.round(frame.readDoubleLE(24)),
              pixel_width: Number(native.pixelWidth(mode)), pixel_height: Number(native.pixelHeight(mode)) };
          });
        }
        throw new RabbitError('platform_error', 'Primary display is unavailable');
      });
    });
  }

  permissions() { return [Boolean(this.native.inputAccess()), Boolean(this.native.captureAccess()), Boolean(this.native.axAccess())]; }

  keep_awake(display) {
    const native = this.native;
    const assertions = [];
    const request = new PowerRequest(() => {
      for (const identifier of [...assertions].reverse()) {
        if (native.powerRelease(identifier) === 0) assertions.splice(assertions.indexOf(identifier), 1);
      }
      if (assertions.length) throw new RabbitError('platform_error', 'Cannot release a macOS keep-awake assertion');
    });
    try {
      const types = ['PreventUserIdleSystemSleep'];
      if (display) types.push('PreventUserIdleDisplaySleep');
      this._string('Rabbit desktop automation', reason => {
        for (const kind of types) {
          this._string(kind, type => {
            const identifier = Buffer.alloc(4);
            if (native.powerCreate(type, 255, reason, identifier) !== 0) throw new RabbitError('platform_error', 'Cannot create a macOS keep-awake assertion');
            assertions.push(identifier.readUInt32LE());
          });
        }
      });
    } catch (error) {
      request.release();
      throw error;
    }
    return request;
  }

  _inputAccess() {
    if (!this._inputWarningEmitted && !this.native.inputAccess()) {
      this._inputWarningEmitted = true;
      process.emitWarning(
        'macOS input preflight did not confirm permission; attempting input anyway. '
        + 'If input has no effect, enable the app running this script in System Settings > '
        + 'Privacy & Security > Device Control and Data Access '
        + '(Accessibility on older macOS versions).',
        { code: 'RABBIT_INPUT_PERMISSION' },
      );
    }
  }
  _key(code, down, flags) {
    const event = this.native.keyEvent(null, code, down ? 1 : 0);
    if (!event) throw new RabbitError('platform_error', 'Cannot create keyboard event');
    this.native.flags(event, flags);
    return event;
  }

  _tap(code, flags = 0) {
    const own = new Map([[0x38, 1 << 17], [0x3c, 1 << 17], [0x3b, 1 << 18], [0x3e, 1 << 18],
      [0x3a, 1 << 19], [0x3d, 1 << 19], [0x37, 1 << 20], [0x36, 1 << 20]]).get(code) || 0;
    this._owned(this._key(code, true, flags | own), down => this._owned(this._key(code, false, flags & ~own), up => {
      this.native.post(0, down); this.native.post(0, up);
    }));
  }

  _resolve(chord) {
    const name = chord.key.toLowerCase();
    if (Object.hasOwn(namedKeys, name)) return [namedKeys[name], 0];
    if ([...chord.key].length !== 1) throw new RabbitError('unsupported', 'Unknown physical key; use input() for Unicode text');
    let character = chord.key;
    if ((chord.control || chord.alt || chord.meta) && character >= 'A' && character <= 'Z') character = character.toLowerCase();
    const expected = Buffer.from(character, 'utf16le');
    const native = this.native;
    return this._owned(native.layoutSource(), source => {
      if (!source) throw new RabbitError('unsupported', 'Cannot read the active keyboard layout');
      const data = native.layoutProperty(source, native.layoutKey);
      if (!data) throw new RabbitError('unsupported', 'The active input method does not expose a keyboard layout; use input()');
      const layout = native.dataBytes(data);
      for (let combination = 0; combination < 4; combination++) {
        const modifiers = (combination & 1 ? 2 : 0) | (combination & 2 ? 8 : 0);
        for (let key = 0; key < 128; key++) {
          const dead = Buffer.alloc(4), length = Buffer.alloc(4), output = Buffer.alloc(16);
          const status = native.translate(layout, key, 0, modifiers, native.keyboardType(), 1, dead, 8, length, output);
          if (status === 0 && length.readUInt32LE() * 2 === expected.length && output.subarray(0, expected.length).equals(expected)) {
            return [key, (combination & 1 ? 1 << 17 : 0) | (combination & 2 ? 1 << 19 : 0)];
          }
        }
      }
      throw new RabbitError('unsupported', 'The active keyboard layout cannot produce this key; use input()');
    });
  }

  press(chord) {
    let [code, flags] = this._resolve(chord);
    this._inputAccess();
    for (const [active, flag] of [[chord.shift, 1 << 17], [chord.control, 1 << 18], [chord.alt, 1 << 19], [chord.meta, 1 << 20]]) {
      if (active) flags |= flag;
    }
    const releases = [];
    let active = 0;
    try {
      for (const [modifier, flag] of [[0x3b, 1 << 18], [0x3a, 1 << 19], [0x38, 1 << 17], [0x37, 1 << 20]]) {
        if (!(flags & flag) || modifier === code) continue;
        active |= flag;
        this._owned(this._key(modifier, true, active), down => {
          releases.push(this._key(modifier, false, active & ~flag));
          this.native.post(0, down);
        });
      }
      this._tap(code, flags);
    } finally {
      for (const event of releases.reverse()) { this.native.post(0, event); this.native.release(event); }
    }
  }

  input(value) {
    this._inputAccess();
    const encoded = Buffer.from(value, 'utf16le');
    this._owned(this._key(0, true, 0), down => this._owned(this._key(0, false, 0), up => {
      this.native.text(down, encoded.length / 2, encoded); this.native.text(up, encoded.length / 2, encoded);
      this.native.post(0, down); this.native.post(0, up);
    }));
  }

  press_native(code) { this._inputAccess(); this._tap(code); }

  move(x, y) {
    this._inputAccess();
    this._owned(this.native.mouseEvent(null, 5, x, y, 0), event => {
      if (!event) throw new RabbitError('platform_error', 'Cannot create pointer event');
      this.native.post(0, event);
    });
  }

  position() {
    return this._pool(() => {
      const point = this._structure(this.native.getClass('NSEvent'), 'mouseLocation', 16);
      const display = this.screen();
      const x = point.readDoubleLE(0), y = display.height - point.readDoubleLE(8);
      if (x < 0 || y < 0 || x >= display.width || y >= display.height) throw new RabbitError('unsupported', 'Pointer is outside the primary display');
      return [x, y];
    });
  }

  async click(button, count) {
    this._inputAccess();
    const [x, y] = this.position();
    const [downType, upType, nativeButton] = { left: [1, 2, 0], right: [3, 4, 1], middle: [25, 26, 2] }[button];
    for (let index = 1; index <= count; index++) {
      this._owned(this.native.mouseEvent(null, downType, x, y, nativeButton), down =>
        this._owned(this.native.mouseEvent(null, upType, x, y, nativeButton), up => {
          if (!down || !up) throw new RabbitError('platform_error', 'Cannot create click events');
          for (const event of [down, up]) { this.native.field(event, 1, index); this.native.post(0, event); }
        }));
      if (index < count) await new Promise(resolve => setTimeout(resolve, 50));
    }
  }

  scroll(horizontal, vertical) {
    this._inputAccess();
    this._owned(this.native.scrollEvent(null, 0, 2, Math.round(vertical * 40), Math.round(-horizontal * 40), 0), event => {
      if (!event) throw new RabbitError('platform_error', 'Cannot create scroll event');
      this.native.post(0, event);
    });
  }

  capture() {
    const native = this.native;
    if (!native.capture) throw new RabbitError('unsupported', 'This macOS release does not provide synchronous CoreGraphics capture');
    return this._owned(native.capture(native.display()), image => {
      if (!image) throw new RabbitError('platform_error', 'CoreGraphics capture returned no image; the API may be unavailable on this OS');
      const width = Number(native.imageWidth(image)), height = Number(native.imageHeight(image));
      if (!width || !height || width * height > 134217728) throw new RabbitError('unsupported', 'Display is too large to capture');
      const rgba = Buffer.alloc(width * height * 4);
      return this._owned(native.colorSpace(native.srgb), space => this._owned(native.bitmap(rgba, width, height, 8, width * 4, space, 0x4001), context => {
        if (!context) throw new RabbitError('platform_error', 'Cannot convert captured pixels');
        native.drawImage(context, 0, 0, width, height, image);
        return { width, height, rgba };
      }));
    });
  }

  _attribute(element, name) {
    return this._string(name, key => {
      const output = Buffer.alloc(8);
      const status = this.native.axAttribute(element, key, output);
      const value = output.readBigUInt64LE();
      if (status === 0) return value;
      if (value) this.native.release(value);
      if (status === -25205 || status === -25212) return 0n;
      throw new RabbitError(status === -25211 ? 'permission_denied' : status === -25204 ? 'timeout' : 'stale_window', `Cannot read ${name} (AXError ${status})`);
    });
  }

  _window(pointer) {
    if (!pointer) return null;
    const native = this.native;
    const window = { pointer, release() {
      if (this.pointer) { native.finalizer.unregister(this); native.release(this.pointer); this.pointer = 0n; }
    } };
    native.finalizer.register(window, pointer, window);
    return window;
  }

  *_iterWindows(bundle_id = '') {
    const native = this.native, deadline = Date.now() + 5000, seen = new Set();
    const info = native.windowInfo(0, 0);
    if (!info) throw new RabbitError('platform_error', 'Cannot enumerate desktop windows');
    try {
      for (let index = 0; index < Number(native.arrayCount(info)); index++) {
        if (Date.now() >= deadline) throw new RabbitError('timeout', 'Window enumeration exceeded five seconds');
        const owner = native.dictionaryValue(native.arrayAt(info, index), native.ownerPid);
        const process = Buffer.alloc(4);
        if (!owner || !native.numberValue(owner, 3, process)) continue;
        const pid = process.readInt32LE();
        if (pid <= 0 || seen.has(pid)) continue;
        seen.add(pid);
        const identifier = this._bundle_id(pid);
        if (bundle_id && identifier !== bundle_id) continue;
        const application = native.axApplication(pid);
        if (!application) continue;
        let windows = 0n;
        try {
          native.axTimeout(application, 0.25);
          try { windows = this._attribute(application, 'AXWindows'); }
          catch (error) { if (['timeout', 'stale_window'].includes(error.code)) continue; throw error; }
          if (!windows || native.typeId(windows) !== native.arrayType()) continue;
          for (let position = 0; position < Number(native.arrayCount(windows)); position++) {
            if (Date.now() >= deadline) throw new RabbitError('timeout', 'Window enumeration exceeded five seconds');
            const window = native.arrayAt(windows, position);
            if (!window) continue;
            native.axTimeout(window, 0.25);
            yield { window, pid, bundle_id: identifier };
          }
        } finally {
          if (windows) native.release(windows);
          native.release(application);
        }
      }
    } finally {
      native.release(info);
    }
  }

  _stringValue(pointer) {
    const native = this.native;
    if (!pointer || native.typeId(pointer) !== native.stringType()) return '';
    const capacity = Number(native.stringCapacity(native.stringLength(pointer), 0x08000100)) + 1;
    if (capacity <= 0 || capacity > 16 * 1024 * 1024) throw new RabbitError('platform_error', 'Native string is too large');
    const buffer = Buffer.alloc(capacity);
    if (!native.stringCopy(pointer, buffer, capacity, 0x08000100)) throw new RabbitError('platform_error', 'Cannot decode the native string');
    const end = buffer.indexOf(0);
    return buffer.toString('utf8', 0, end < 0 ? buffer.length : end);
  }

  _bundle_id(process) {
    return this._pool(() => {
      const application = this._message('pointer', this.native.getClass('NSRunningApplication'),
        'runningApplicationWithProcessIdentifier:', [['int32', process]]);
      if (!application) return null;
      return this._stringValue(this._message('pointer', application, 'bundleIdentifier')) || null;
    });
  }

  _windowTitle(window) {
    let title;
    try { title = this._attribute(window, 'AXTitle'); }
    catch (error) { if (['timeout', 'stale_window'].includes(error.code)) return ''; throw error; }
    return this._owned(title, pointer => this._stringValue(pointer));
  }

  list_windows() {
    const result = [];
    try {
      for (const { window, pid, bundle_id } of this._iterWindows()) {
        const title = this._windowTitle(window);
        this.native.axTimeout(window, 5);
        result.push({ window: this._window(this.native.retain(window)), title, pid, bundle_id });
      }
      return result;
    } catch (error) {
      for (const entry of result) entry.window.release();
      throw error;
    }
  }

  find_window(title, class_name, bundle_id = '') {
    if (class_name) throw new RabbitError('unsupported', 'Window class selectors are Windows-specific');
    for (const { window } of this._iterWindows(bundle_id)) {
      if (!title || this._windowTitle(window) === title) {
        this.native.axTimeout(window, 5);
        return this._window(this.native.retain(window));
      }
    }
    return null;
  }

  _frontmostPid() {
    return this._pool(() => {
      const workspace = this._message('pointer', this.native.getClass('NSWorkspace'), 'sharedWorkspace');
      if (!workspace) throw new RabbitError('platform_error', 'Cannot access NSWorkspace');
      const application = this._message('pointer', workspace, 'frontmostApplication');
      return application ? this._message('int32', application, 'processIdentifier') : 0;
    });
  }

  focused_window() {
    const process = this._frontmostPid();
    if (process <= 0) return null;
    return this._owned(this.native.axApplication(process), application => {
      if (!application) throw new RabbitError('platform_error', "Cannot create the application's Accessibility reference");
      this.native.axTimeout(application, 5);
      const window = this._attribute(application, 'AXFocusedWindow');
      if (window) this.native.axTimeout(window, 5);
      return this._window(window);
    });
  }

  window_rect(window) {
    const native = this.native;
    return this._owned(this._attribute(window.pointer, 'AXPosition'), position =>
      this._owned(this._attribute(window.pointer, 'AXSize'), size => {
        if (!position || !size || native.typeId(position) !== native.axValueType() || native.typeId(size) !== native.axValueType()) throw new RabbitError('stale_window', 'Window geometry is unavailable');
        const origin = Buffer.alloc(16), extent = Buffer.alloc(16);
        if (!native.axValue(position, 1, origin) || !native.axValue(size, 2, extent)) throw new RabbitError('stale_window', 'Invalid window geometry');
        const x = origin.readDoubleLE(0), y = origin.readDoubleLE(8), display = this.screen();
        if (x < 0 || y < 0 || x >= display.width || y >= display.height) throw new RabbitError('unsupported', 'Window is outside the primary display');
        return [x, y, extent.readDoubleLE(0), extent.readDoubleLE(8)];
      }));
  }

  cursor_id() { throw new RabbitError('unsupported', 'Cursor resource identifiers are Windows-specific'); }

  cursor_hash() {
    return this._pool(() => {
      const native = this.native;
      const cursorClass = native.getClass('NSCursor');
      const selector = native.selector('currentSystemCursor');
      if (!cursorClass || !this._message('uint8', cursorClass, 'respondsToSelector:', [['pointer', selector]])) {
        throw new RabbitError('unsupported', 'NSCursor.currentSystemCursor is unavailable');
      }
      const cursor = this._message('pointer', cursorClass, 'currentSystemCursor');
      if (!cursor) throw new RabbitError('unsupported', 'The system cursor image is unavailable');
      const source = this._message('pointer', cursor, 'image');
      if (!source) throw new RabbitError('unsupported', 'The system cursor has no image');
      const hotspot = this._structure(cursor, 'hotSpot', 16);
      const hotspotX = hotspot.readDoubleLE(0), hotspotY = hotspot.readDoubleLE(8);
      if (!Number.isFinite(hotspotX) || !Number.isFinite(hotspotY)) {
        throw new RabbitError('platform_error', 'The system cursor has an invalid hotspot');
      }
      const image = this._message('pointer', source, 'CGImageForProposedRect:context:hints:', [
        ['pointer', null], ['pointer', null], ['pointer', null],
      ]);
      if (!image) throw new RabbitError('unsupported', 'Cannot obtain the system cursor pixels');
      const width = Number(native.imageWidth(image)), height = Number(native.imageHeight(image));
      if (!(width > 0 && width <= 4096 && height > 0 && height <= 4096)) {
        throw new RabbitError('unsupported', 'Invalid or oversized cursor image');
      }
      const rgba = Buffer.alloc(width * height * 4);
      return this._owned(native.colorSpace(native.srgb), space => {
        if (!space) throw new RabbitError('platform_error', 'Cannot create the cursor color space');
        return this._owned(native.bitmap(rgba, width, height, 8, width * 4, space, 0x4001), context => {
          if (!context) throw new RabbitError('platform_error', 'Cannot convert cursor pixels');
          native.drawImage(context, 0, 0, width, height, image);
          const header = Buffer.alloc(24);
          header.writeUInt32LE(width, 0);
          header.writeUInt32LE(height, 4);
          header.writeDoubleLE(hotspotX || 0, 8);
          header.writeDoubleLE(hotspotY || 0, 16);
          return crc32(rgba, crc32(header));
        });
      });
    });
  }
}

module.exports = { Backend };