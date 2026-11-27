'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const packagePath = process.env.RABBIT_TEST_PACKAGE || path.join(path.dirname(__dirname), 'src');
const { Rabbit } = require(packagePath);
const { keyChord } = require(path.join(path.dirname(__dirname), 'src', 'contracts'));

const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'bot_contract.json'), 'utf8'));

class FakeBackend {
  constructor() { this.pointer = [0, 0]; this.typed = ''; this.keys = []; this.bundle_id = null; }
  screen() {
    const [width, height, pixel_width, pixel_height] = fixture.screen;
    return { width, height, pixel_width, pixel_height };
  }
  permissions() { return [true, true, true]; }
  press(chord) { this.keys.push(chord); }
  input(value) { this.typed += value; }
  press_native(value) { this.keys.push(value); }
  move(x, y) { this.pointer = [x, y]; }
  position() { return this.pointer; }
  click(button, count) { this.clicked = [button, count]; }
  scroll(horizontal, vertical) { this.scrolled = [horizontal, vertical]; }
  capture() {
    const [width, height] = fixture.screen.slice(2);
    const rgba = Buffer.alloc(width * height * 4);
    for (let offset = 3; offset < rgba.length; offset += 4) rgba[offset] = 255;
    const [left, top, regionWidth, regionHeight] = fixture.color_region;
    for (let row = top; row < top + regionHeight; row++) {
      for (let column = left; column < left + regionWidth; column++) rgba[(row * width + column) * 4] = 255;
    }
    return { width, height, rgba };
  }
  focused_window() { return { release() {} }; }
  list_windows() {
    return [
      { window: this.focused_window(), title: 'Document', pid: 123, bundle_id: this.bundle_id },
      { window: this.focused_window(), title: 'Settings', pid: 456, bundle_id: this.bundle_id },
    ];
  }
  find_window(title, class_name, bundle_id = '') {
    this.windowSelector = [title, class_name, bundle_id];
    return title === 'missing' ? null : this.focused_window();
  }
  window_rect() { return [...fixture.window_rect]; }
  cursor_id() { return 42; }
}

function context() {
  const backend = new FakeBackend();
  return { backend, bot: new Rabbit({ backend, platform: 'win32' }) };
}

test('public package uses built-in FFI', () => {
  const rabbit = require(packagePath);
  assert.equal(typeof require('node:ffi').DynamicLibrary, 'function');
  assert.equal(typeof rabbit.Rabbit, 'function');
  assert.equal(rabbit.coordinate_mode(), 'normalized');
  for (const name of ['window_list', 'window_find', 'window_focused', 'window_rect', 'window_release']) {
    assert.equal(typeof rabbit[name], 'function');
  }
});

test('keyboard and Unicode contracts', async () => {
  const { bot, backend } = context();
  for (const key of fixture.portable_keys) await bot.press(key);
  assert.equal(backend.keys[0].key, 'F12');
  assert.equal(backend.keys[1].key, '}');
  assert.equal(backend.keys[2].control, true);
  assert.equal(backend.keys[3].key, '+');
  assert.equal(keyChord('Primary+A', 'darwin').meta, true);
  await bot.input(fixture.text);
  assert.equal(backend.typed, fixture.text);
  for (const key of ['', 'unknown+key', 'constructor+key', '__proto__+key']) {
    await assert.rejects(bot.press(key), { code: 'invalid_argument' });
  }
  await assert.rejects(bot.input('\ud800'), { code: 'invalid_argument' });
});

test('validates arguments before native calls', async () => {
  const { bot } = context();
  for (const value of [true, -1, 1.5, NaN, Infinity, 2n ** 100n]) await assert.rejects(bot.sleep(value), { code: 'invalid_argument' });
  await assert.rejects(bot.press(), { code: 'invalid_argument' });
  await assert.rejects(bot.press('F12', 'extra'), { code: 'invalid_argument' });
  assert.throws(() => bot.coordinate_mode('guess'), { code: 'invalid_argument' });
  await assert.rejects(bot.moveto(-1, 0), { code: 'unsupported' });
});

test('capture, matching, and pointer coordinates agree', async () => {
  const { bot, backend } = context();
  let [width, height, rgba] = await bot.screenshot();
  assert.deepEqual([width, height, rgba.length], [4, 4, 64]);
  const match = await bot.findcolor(fixture.color, 0, 0, 4, 4, 0);
  assert.deepEqual(match, fixture.normalized_match);
  await bot.moveto(...match);
  assert.deepEqual(backend.pointer, match);
  assert.deepEqual(await bot.findcolor(0x00ff00, 0, 0, 4, 4, 0), [-1, -1]);
  bot.coordinate_mode('native');
  [width, height, rgba] = await bot.screenshot();
  assert.deepEqual([width, height, rgba.length], [8, 8, 256]);
  assert.deepEqual(await bot.findcolor(fixture.color, 0, 0, 8, 8, 0), fixture.native_match);
  await bot.moveto(6, 4);
  assert.deepEqual(backend.pointer, [3, 2]);
  assert.deepEqual(await bot.position(), [6, 4]);
});

test('window references and mode reset', async () => {
  const { bot } = context();
  let reference = await bot.window_focused();
  assert.deepEqual(await bot.window_rect(reference), fixture.window_rect);
  bot.coordinate_mode('native');
  assert.deepEqual(await bot.window_rect(reference), [2, 2, 4, 4]);
  await bot.window_release(reference);
  await assert.rejects(bot.window_rect(reference), { code: 'stale_window' });
  reference = await bot.window_focused();
  bot.reset();
  assert.equal(bot.coordinate_mode(), 'normalized');
  await assert.rejects(bot.window_rect(reference), { code: 'stale_window' });
  assert.equal(await bot.window_find('missing'), 0);
});

test('window listing returns usable references', async () => {
  const { bot } = context();
  const windows = await bot.window_list();
  assert.deepEqual(windows.map(window => [window.title, window.pid]), [['Document', 123], ['Settings', 456]]);
  assert.equal(new Set(windows.map(window => window.id)).size, 2);
  assert.ok(windows.every(window => window.bundle_id === null));
  for (const window of windows) {
    assert.deepEqual(await bot.window_rect(window.id), fixture.window_rect);
    await bot.window_release(window.id);
  }
  assert.equal(bot._windows.size, 0);
});

test('window listing handles an empty desktop', async () => {
  const { bot, backend } = context();
  backend.list_windows = () => [];
  assert.deepEqual(await bot.window_list(), []);
});

test('macOS bundle selector and list metadata', async () => {
  const backend = new FakeBackend();
  backend.bundle_id = 'com.example.Editor';
  const bot = new Rabbit({ backend, platform: 'darwin' });
  assert.ok((await bot.window_list()).every(window => window.bundle_id === 'com.example.Editor'));
  assert.ok(await bot.window_find('', '', 'com.example.Editor'));
  assert.deepEqual(backend.windowSelector, ['', '', 'com.example.Editor']);
  await bot.window_find('Document', '', 'com.example.Editor');
  assert.deepEqual(backend.windowSelector, ['Document', '', 'com.example.Editor']);
});

test('window selectors reject invalid or wrong-platform values', async () => {
  const { bot, backend } = context();
  await assert.rejects(bot.window_find(), { code: 'invalid_argument' });
  await assert.rejects(bot.window_find('Document', '', 'invalid\0id'), { code: 'invalid_argument' });
  await assert.rejects(bot.window_find('Document', '', 'com.example.Editor'), { code: 'unsupported' });
  const mac = new Rabbit({ backend, platform: 'darwin' });
  await assert.rejects(mac.window_find('Document', 'EditorWindow'), { code: 'unsupported' });
  await bot.window_find('', 'EditorWindow');
  assert.deepEqual(backend.windowSelector, ['', 'EditorWindow', '']);
});

test('window listing releases native references after cancellation', async () => {
  const { bot, backend } = context();
  let released = 0;
  backend.list_windows = () => {
    bot.cancel();
    return [{ window: { release() { released++; } }, title: 'Document', pid: 123 }];
  };
  await assert.rejects(bot.window_list(), { code: 'cancelled' });
  assert.equal(released, 1);
  assert.equal(bot._windows.size, 0);
});

test('window listing limits are atomic and release returned native references', async () => {
  const { bot, backend } = context();
  let released = 0;
  bot._windows = new Map(Array.from({ length: 4095 }, (_, index) => [index + 1, {}]));
  backend.list_windows = () => [1, 2].map(pid => ({ window: { release() { released++; } }, title: '', pid }));
  await assert.rejects(bot.window_list(), { code: 'invalid_argument' });
  assert.equal(bot._windows.size, 4095);
  assert.equal(bot._nextWindow, 1);
  assert.equal(released, 2);
});

test('clicks and optional capabilities', async () => {
  const { bot, backend } = context();
  await bot.doubleclick();
  assert.deepEqual(backend.clicked, ['left', 2]);
  await bot.rightclick();
  assert.deepEqual(backend.clicked, ['right', 1]);
  for (const feature of fixture.unsupported_capabilities) assert.equal(bot.capability(feature), false);
  await assert.rejects(bot.system_hotkey(0, 0, 0), { code: 'unsupported' });
  await assert.rejects(bot.mouse_get_cursor_hash(), { code: 'unsupported' });
});

test('pause, resume, and cancellation', { timeout: 5000 }, async () => {
  const { bot, backend } = context();
  bot.pause();
  const pending = bot.input('A');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(backend.typed, '');
  assert.throws(() => bot.reset(), { code: 'invalid_argument' });
  bot.resume();
  await pending;
  assert.equal(backend.typed, 'A');
  const sleeper = bot.sleep(60000);
  const cancelled = assert.rejects(sleeper, { code: 'cancelled' });
  await new Promise(resolve => setImmediate(resolve));
  bot.cancel();
  await cancelled;
  bot.reset();
  await bot.sleep(0);
});

test('Win64 INPUT buffers have stable layouts', () => {
  const { keyboard, mouse } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'win32'));
  const key = keyboard(65, 2);
  assert.equal(key.length, 40);
  assert.equal(key.readUInt32LE(0), 1);
  assert.equal(key.readUInt16LE(8), 65);
  assert.equal(key.readUInt32LE(12), 2);
  const pointer = mouse(0x8001, 0, 123, 456);
  assert.equal(pointer.readInt32LE(8), 123);
  assert.equal(pointer.readInt32LE(12), 456);
  assert.equal(pointer.readUInt32LE(20), 0x8001);
});

test('macOS input preflight warns once and still attempts input', testContext => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  backend.native = { inputAccess: () => 0 };
  const calls = [];
  backend._tap = code => calls.push(code);
  const warning = testContext.mock.method(process, 'emitWarning', () => {});

  backend.press_native(12);
  backend.press_native(13);

  assert.deepEqual(calls, [12, 13]);
  assert.equal(warning.mock.callCount(), 1);
  assert.match(warning.mock.calls[0].arguments[0], /attempting input anyway/);
  assert.equal(warning.mock.calls[0].arguments[1].code, 'RABBIT_INPUT_PERMISSION');
});

test('macOS input preflight does not warn when permission is confirmed', testContext => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  backend.native = { inputAccess: () => 1 };
  const calls = [];
  backend._tap = code => calls.push(code);
  const warning = testContext.mock.method(process, 'emitWarning', () => {});

  backend.press_native(12);

  assert.deepEqual(calls, [12]);
  assert.equal(warning.mock.callCount(), 0);
});

test('macOS focused window queries the frontmost application directly', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const calls = [];
  backend._axAccess = () => {};
  backend._frontmostPid = () => 123;
  backend.native = {
    axApplication(process) { calls.push(['application', process]); return 100n; },
    axTimeout(pointer, seconds) { calls.push(['timeout', pointer, seconds]); },
    release(pointer) { calls.push(['release', pointer]); },
  };
  backend._attribute = (pointer, name) => { calls.push(['attribute', pointer, name]); return 200n; };
  backend._window = pointer => ({ pointer });

  assert.deepEqual(backend.focused_window(), { pointer: 200n });
  assert.deepEqual(calls, [
    ['application', 123],
    ['timeout', 100n, 5],
    ['attribute', 100n, 'AXFocusedWindow'],
    ['timeout', 200n, 5],
    ['release', 100n],
  ]);
});

test('macOS focused window handles no frontmost application', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  backend._axAccess = () => {};
  backend._frontmostPid = () => 0;

  assert.equal(backend.focused_window(), null);
});

test('macOS focused window handles an application without a focused window', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const released = [];
  backend._axAccess = () => {};
  backend._frontmostPid = () => 123;
  backend.native = {
    axApplication() { return 100n; },
    axTimeout() {},
    release(pointer) { released.push(pointer); },
  };
  backend._attribute = () => 0n;

  assert.equal(backend.focused_window(), null);
  assert.deepEqual(released, [100n]);
});

test('Windows enumeration unregisters callbacks on success and failure', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'win32'));
  for (const fail of [false, true]) {
    const backend = Object.create(Backend.prototype);
    let callback, active = false, unregistered = 0;
    const titles = new Map([[1n, 'Document'], [2n, fixture.text]]);
    backend._window = handle => titles.has(handle) ? { handle, process: Number(handle) + 100 } : null;
    backend.native = {
      user: {
        registerCallback(signature, handler) { callback = handler; return 99n; },
        unregisterCallback(pointer) {
          assert.equal(pointer, 99n);
          assert.equal(active, false);
          unregistered++;
        },
      },
      enumWindows(pointer) {
        assert.equal(pointer, 99n);
        active = true;
        try {
          for (const handle of [1n, 2n, 3n]) if (!callback(handle, 0n)) return 0;
          return 1;
        } finally { active = false; }
      },
      windowTextLength(handle) {
        if (fail) throw new Error('Cannot read title');
        return titles.get(handle).length;
      },
      windowText(handle, buffer) {
        const title = titles.get(handle);
        buffer.write(title, 'utf16le');
        return title.length;
      },
    };
    if (fail) assert.throws(() => backend.list_windows(), /Cannot read title/);
    else assert.deepEqual(backend.list_windows().map(window => [window.title, window.pid]), [['Document', 101], [fixture.text, 102]]);
    assert.equal(unregistered, 1);
  }
});

test('macOS listing and lookup retain returned windows and close enumeration', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const retained = [];
  let closed = 0;
  backend._iterWindows = function* (bundle_id = '') {
    try {
      for (const entry of [
        { window: 100n, pid: 123, bundle_id: 'com.example.Editor' },
        { window: 200n, pid: 456, bundle_id: null },
      ]) {
        if (!bundle_id || entry.bundle_id === bundle_id) yield entry;
      }
    } finally { closed++; }
  };
  backend._windowTitle = window => window === 100n ? 'Document' : fixture.text;
  backend.native = {
    axTimeout() {},
    retain(window) { retained.push(window); return window; },
  };
  backend._window = pointer => ({ pointer, release() {} });

  const windows = backend.list_windows();
  assert.deepEqual(windows.map(window => [window.title, window.pid]), [['Document', 123], [fixture.text, 456]]);
  assert.deepEqual(windows.map(window => window.bundle_id), ['com.example.Editor', null]);
  assert.deepEqual(retained, [100n, 200n]);
  assert.equal(closed, 1);
  assert.equal(backend.find_window('Document', '').pointer, 100n);
  assert.equal(closed, 2);
  assert.equal(backend.find_window('', '', 'com.example.Editor').pointer, 100n);
  assert.equal(backend.find_window('Document', '', 'com.example.Other'), null);
  assert.equal(backend.find_window('missing', '', 'com.example.Editor'), null);
});

test('macOS bundle ID is copied before the autorelease pool is closed', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const calls = [];
  let pooled = false;
  backend.native = { getClass: name => { assert.equal(name, 'NSRunningApplication'); return 1n; } };
  backend._pool = action => { pooled = true; try { return action(); } finally { pooled = false; } };
  backend._message = (result, receiver, selector, arguments_) => {
    calls.push([receiver, selector, arguments_]);
    return selector === 'runningApplicationWithProcessIdentifier:' ? 2n : 3n;
  };
  backend._stringValue = pointer => {
    assert.equal(pooled, true);
    assert.equal(pointer, 3n);
    return 'com.example.Editor';
  };
  assert.equal(backend._bundle_id(123), 'com.example.Editor');
  assert.deepEqual(calls[0], [1n, 'runningApplicationWithProcessIdentifier:', [['int32', 123]]]);
  assert.equal(pooled, false);
  backend._message = () => 0n;
  assert.equal(backend._bundle_id(999), null);
});

test('macOS listing releases retained references when enumeration fails', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const released = [];
  backend._iterWindows = function* () {
    yield { window: 100n, pid: 123 };
    throw new Error('Enumeration failed');
  };
  backend._windowTitle = () => 'Document';
  backend.native = { axTimeout() {}, retain: window => window };
  backend._window = pointer => ({ pointer, release() { released.push(pointer); } });

  assert.throws(() => backend.list_windows(), /Enumeration failed/);
  assert.deepEqual(released, [100n]);
});