'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { crc32 } = require('node:zlib');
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
  cursor_hash() { return 0x89abcdef; }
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
  for (const name of ['window_list', 'window_find', 'window_focused', 'window_rect', 'window_release', 'keep_awake']) {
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
  assert.equal(await bot.moveto(-1, 0), undefined);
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

test('adaptive color matching uses one capture and reference', async () => {
  for (const sample of fixture.lighting_samples) {
    const { bot, backend } = context();
    backend.screen = () => ({ width: 5, height: 5, pixel_width: 5, pixel_height: 5 });
    const rgba = Buffer.alloc(100, Buffer.from([16, 32, 48, 255]));
    rgba.set(sample.rgb, 48);
    let captures = 0;
    backend.capture = () => { captures++; return { width: 5, height: 5, rgba }; };
    assert.deepEqual(await bot.findcolor(0x902020, 0, 0, 5, 5, 0.3, true), sample.match ? [2, 2] : [-1, -1], sample.name);
    assert.equal(captures, 1);
  }
});

test('adaptive color mode keeps legacy behavior as the default', async () => {
  const { bot, backend } = context();
  backend.screen = () => ({ width: 1, height: 1, pixel_width: 1, pixel_height: 1 });
  backend.capture = () => ({ width: 1, height: 1, rgba: Buffer.from([36, 8, 8, 255]) });
  assert.deepEqual(await bot.findcolor(0x902020, 0, 0, 1, 1, 0.3), [-1, -1]);
  assert.deepEqual(await bot.findcolor(0x902020, 0, 0, 1, 1, 0, true), [0, 0]);
});

test('adaptive color matching has no target size requirement', async () => {
  for (const extent of [1, 3, 5]) {
    const { bot, backend } = context();
    backend.screen = () => ({ width: 7, height: 7, pixel_width: 7, pixel_height: 7 });
    const rgba = Buffer.alloc(196, Buffer.from([16, 32, 48, 255]));
    const start = 3 - Math.floor(extent / 2);
    for (let row = start; row < start + extent; row++) {
      for (let column = start; column < start + extent; column++) rgba.set([36, 8, 8], (row * 7 + column) * 4);
    }
    backend.capture = () => ({ width: 7, height: 7, rgba });
    assert.deepEqual(await bot.findcolor(0x902020, 0, 0, 7, 7, 0.3, true), [3, 3]);
  }
});

test('adaptive color statistics are limited to the search region', async () => {
  const { bot, backend } = context();
  backend.screen = () => ({ width: 7, height: 7, pixel_width: 7, pixel_height: 7 });
  const rgba = Buffer.alloc(196, 255);
  for (let row = 2; row < 5; row++) {
    for (let column = 2; column < 5; column++) rgba.set([1, 2, 3], (row * 7 + column) * 4);
  }
  rgba.set([18, 4, 4], 96);
  backend.capture = () => ({ width: 7, height: 7, rgba });
  assert.deepEqual(await bot.findcolor(0x902020, 2, 2, 3, 3, 0.3, true), [3, 3]);
});

test('adaptive color prefers nearest center and respects bounds', async () => {
  const { bot, backend } = context();
  backend.screen = () => ({ width: 7, height: 7, pixel_width: 7, pixel_height: 7 });
  const rgba = Buffer.alloc(196, Buffer.from([16, 32, 48, 255]));
  for (const [row, column, color] of [[0, 0, [144, 32, 32]], [1, 1, [144, 32, 32]], [4, 4, [36, 8, 8]]]) {
    rgba.set(color, (row * 7 + column) * 4);
  }
  backend.capture = () => ({ width: 7, height: 7, rgba });
  assert.deepEqual(await bot.findcolor(0x902020, 1, 1, 5, 5, 0.3, true), [4, 4]);
  assert.deepEqual(await bot.findcolor(0x902020, 5, 5, 2, 2, 0.3, true), [-1, -1]);
});

test('adaptive color validation happens before capture', async () => {
  const { bot, backend } = context();
  let captures = 0;
  backend.capture = () => { captures++; throw new Error('Unexpected capture'); };
  for (const adaptive of [null, 1, 'true']) {
    await assert.rejects(bot.findcolor(0x902020, 0, 0, 4, 4, 0.3, adaptive), { code: 'invalid_argument' });
  }
  await assert.rejects(bot.findcolor(0, 0, 0, 4, 4, 0.3, true), { code: 'invalid_argument' });
  assert.equal(captures, 0);
});

test('window references and mode reset', async () => {
  const { bot } = context();
  let reference = await bot.window_focused();
  assert.deepEqual(await bot.window_rect(reference), fixture.window_rect);
  bot.coordinate_mode('native');
  assert.deepEqual(await bot.window_rect(reference), [2, 2, 4, 4]);
  await bot.window_release(reference);
  assert.equal(await bot.window_rect(reference), null);
  reference = await bot.window_focused();
  bot.reset();
  assert.equal(bot.coordinate_mode(), 'normalized');
  assert.equal(await bot.window_rect(reference), null);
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
  assert.equal(await bot.window_find('Document', '', 'com.example.Editor'), 0);
  const mac = new Rabbit({ backend, platform: 'darwin' });
  assert.equal(await mac.window_find('Document', 'EditorWindow'), 0);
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
  assert.equal(await bot.system_hotkey(0, 0, 0), undefined);
  assert.equal(await bot.mouse_get_cursor_hash(), 0x89abcdef);
});

test('cursor IDs stay separate from legacy fallback and platform hashes', async () => {
  const { bot, backend } = context();
  let calls = 0;
  backend.cursor_hash = () => { calls++; return 0x89abcdef; };
  assert.equal(bot.capability('cursor_id'), true);
  assert.equal(bot.capability('cursor_hash'), true);
  assert.equal(await bot.mouse_get_cursor_id(), 42);
  assert.equal(await bot.mouse_get_cursor(), 42);
  assert.equal(calls, 0);
  assert.equal(await bot.mouse_get_cursor_hash(), 0x89abcdef);
  bot.coordinate_mode('native');
  assert.equal(await bot.mouse_get_cursor_hash(), 0x89abcdef);
  backend.cursor_id = () => 0;
  assert.equal(await bot.mouse_get_cursor_id(), 0);
  assert.equal(calls, 2);
  assert.equal(await bot.mouse_get_cursor(), 0x89abcdef);
  const hash = backend.cursor_hash;
  backend.cursor_hash = () => { calls++; return 0; };
  assert.equal(await bot.mouse_get_cursor(), 0);
  backend.cursor_hash = hash;

  const mac = new Rabbit({ backend, platform: 'darwin' });
  assert.equal(mac.capability('cursor_id'), false);
  assert.equal(mac.capability('cursor_hash'), true);
  assert.equal(await mac.mouse_get_cursor_hash(), 0x89abcdef);
  mac.coordinate_mode('native');
  assert.equal(await mac.mouse_get_cursor_hash(), 0x89abcdef);
  assert.equal(await mac.mouse_get_cursor_id(), 0);
  assert.equal(await mac.mouse_get_cursor(), null);
  await assert.rejects(mac.mouse_get_cursor_hash('extra'), { code: 'invalid_argument' });
  mac.cancel();
  await assert.rejects(mac.mouse_get_cursor_hash(), { code: 'cancelled' });
  await assert.rejects(mac.mouse_get_cursor_id(), { code: 'cancelled' });
  assert.equal(calls, 6);
});

function winCursorBackend() {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'win32'));
  const backend = Object.create(Backend.prototype);
  const state = {
    handle: 101n, snapshot: 102n, flags: 0, resource: 42, width: 2, height: 1, hotspot: [1, 0], monochrome: false,
    pixel: Buffer.from([16, 32, 48, 0]), deleted: [], selected: [], deletedDcs: [], released: [], draws: 0, icons: 0,
    copied: [], destroyed: [], cursorReads: 0, error: 6,
  };
  const pixels = Buffer.alloc(8);
  backend.native = {
    dpi: () => 1n,
    cursor: cursor => {
      state.cursorReads++;
      cursor.writeUInt32LE(state.flags, 4); cursor.writeBigUInt64LE(state.handle, 8); return 1;
    },
    copyImage: (handle, type, width, height, flags) => {
      assert.deepEqual([handle, type, width, height, flags], [state.handle, 2, 0, 0, 0]);
      state.copied.push([handle, type, width, height, flags]);
      return state.snapshot;
    },
    destroyCursor: handle => { state.destroyed.push(handle); return 1; },
    icon: (handle, icon) => {
      state.icons++;
      icon.writeBigUInt64LE(201n, 16); icon.writeBigUInt64LE(202n, 24);
      icon.writeUInt16LE(state.resource, 32); return 1;
    },
    cursorImage: (handle, icon) => {
      assert.equal(handle, state.snapshot);
      icon.writeUInt32LE(state.hotspot[0], 4); icon.writeUInt32LE(state.hotspot[1], 8);
      icon.writeBigUInt64LE(201n, 16); icon.writeBigUInt64LE(state.monochrome ? 0n : 202n, 24); return 1;
    },
    bitmapInfo: (handle, size, bounds) => {
      assert.equal(handle, state.monochrome ? 201n : 202n);
      bounds.writeInt32LE(state.width, 4); bounds.writeInt32LE(state.height * (state.monochrome ? 2 : 1), 8); return size;
    },
    getDc: () => 301n, createDc: () => 302n,
    dib: (screen, info, mode, output) => { output.writeBigUInt64LE(305n); return 303n; },
    select: (dc, object) => { state.selected.push([dc, object]); return 304n; },
    drawIcon: (dc, x, y, handle, width, height, step, brush, flags) => {
      assert.deepEqual([handle, width, height, step, flags], [state.snapshot, 2, 1, 0, 3]);
      state.draws++; state.pixel.copy(pixels); return 1;
    },
    flush: () => 1,
    lastError: () => state.error,
    setLastError: code => { assert.equal(code, 0); },
    ffi: { toBuffer: (pointer, size, copy = true) => {
      assert.equal(size, 8);
      assert.equal(copy, false, 'Cursor rendering must use a live writable DIB view');
      return copy ? Buffer.from(pixels) : pixels;
    } },
    deleteObject: object => state.deleted.push(object),
    deleteDc: dc => state.deletedDcs.push(dc),
    releaseDc: (window, dc) => state.released.push([window, dc]),
  };
  return { backend, state };
}

test('Windows IDs return zero when unavailable, with no image fallback', () => {
  const { backend, state } = winCursorBackend();
  backend.native.cursorImage = () => { throw new Error('Unexpected image fallback'); };
  for (const flags of [0, 1, 2]) {
    for (const resource of [0, 42]) {
      state.flags = flags; state.resource = resource;
      assert.equal(backend.cursor_id(), resource);
    }
  }
  state.handle = 0n;
  assert.equal(backend.cursor_id(), 0);
  assert.equal(state.icons, 6);
  backend.native.cursor = () => 0;
  assert.equal(backend.cursor_id(), 0);
  assert.equal(state.draws, 0);
  assert.deepEqual(state.copied, []);
  assert.deepEqual(state.destroyed, []);
  const second = winCursorBackend();
  const icon = second.backend.native.icon;
  second.backend.native.icon = (...args) => { icon(...args); return 0; };
  assert.equal(second.backend.cursor_id(), 0);
  assert.deepEqual(second.state.deleted, [201n, 202n]);
  assert.equal(second.state.draws, 0);
});

test('Windows hashes encode image, transparency and hotspot and release GDI objects', () => {
  const { backend, state } = winCursorBackend();
  const header = Buffer.from('0200000001000000000000000000f03f0000000000000000', 'hex');
  const rgba = Buffer.from('302010ff000000ff302010ffffffffffff', 'hex');
  const original = backend.cursor_hash();
  assert.equal(original, crc32(Buffer.concat([header, rgba])));
  assert.deepEqual(state.selected, [[302n, 303n], [302n, 304n]]);
  assert.deepEqual(state.deleted, [303n, 201n, 202n]);
  assert.deepEqual(state.deletedDcs, [302n]);
  assert.deepEqual(state.released, [[null, 301n]]);
  assert.deepEqual(state.copied, [[101n, 2, 0, 0, 0]]);
  assert.deepEqual(state.destroyed, [102n]);
  state.handle = 999n; state.pixel[3] = 255;
  assert.equal(backend.cursor_hash(), original);
  state.pixel[0] = 17;
  assert.notEqual(backend.cursor_hash(), original);
  state.pixel[0] = 16; state.hotspot[0] = 0;
  assert.notEqual(backend.cursor_hash(), original);
});

test('Windows monochrome cursors use half the mask height', () => {
  const { backend, state } = winCursorBackend();
  state.monochrome = true;
  backend.cursor_hash();
  assert.equal(state.draws, 2);
  assert.deepEqual(state.deleted, [303n, 201n]);
});

test('Windows invalid or missing cursor images fail before allocation', () => {
  for (const width of [0, 4097]) {
    const { backend, state } = winCursorBackend();
    state.width = width;
    backend.native.dib = () => { throw new Error('Unexpected allocation'); };
    assert.throws(() => backend.cursor_hash(), { code: 'unsupported' });
  }
  const { backend, state } = winCursorBackend();
  state.handle = 0n;
  assert.throws(() => backend.cursor_hash(), { code: 'unsupported' });
  assert.deepEqual(state.deleted, []);
  assert.deepEqual(state.copied, []);
  assert.deepEqual(state.destroyed, []);
});

test('Windows cursor drawing failures release owned resources', () => {
  const { backend, state } = winCursorBackend();
  backend.native.drawIcon = () => 0;
  assert.throws(() => backend.cursor_hash(), /DrawIconEx, WinError 6/);
  assert.deepEqual(state.deleted, [303n, 201n, 202n]);
  assert.deepEqual(state.deletedDcs, [302n]);
  assert.deepEqual(state.released, [[null, 301n]]);
  assert.deepEqual(state.destroyed, [102n]);
});

test('Windows hashes use one owned snapshot even when the game replaces the source cursor', () => {
  const { backend, state } = winCursorBackend();
  const copy = backend.native.copyImage, draw = backend.native.drawIcon;
  backend.native.copyImage = (...args) => { const result = copy(...args); state.handle = 999n; return result; };
  backend.native.drawIcon = (...args) => { const result = draw(...args); state.handle++; return result; };
  const header = Buffer.from('0200000001000000000000000000f03f0000000000000000', 'hex');
  const rgba = Buffer.from('302010ff000000ff302010ffffffffffff', 'hex');
  assert.equal(backend.cursor_hash(), crc32(Buffer.concat([header, rgba])));
  assert.deepEqual(state.copied, [[101n, 2, 0, 0, 0]]);
  assert.deepEqual(state.destroyed, [102n]);
  assert.equal(state.cursorReads, 1);
  assert.equal(state.draws, 2);
});

test('Windows snapshot acquisition retries with a fresh handle after invalidation', () => {
  const { backend, state } = winCursorBackend();
  const copy = backend.native.copyImage;
  backend.native.copyImage = (...args) => {
    if (state.copied.length === 0) {
      state.copied.push(args); state.handle = 999n; return 0n;
    }
    return copy(...args);
  };
  state.error = 1402;
  assert.equal(typeof backend.cursor_hash(), 'number');
  assert.deepEqual(state.copied, [[101n, 2, 0, 0, 0], [999n, 2, 0, 0, 0]]);
  assert.equal(state.cursorReads, 2);
  assert.deepEqual(state.destroyed, [102n]);
});

test('Windows snapshot retries are bounded and limited to invalid-handle errors', () => {
  for (const code of [6, 1402, 1414, 0, 5, 8]) {
    const { backend, state } = winCursorBackend();
    state.error = code;
    backend.native.copyImage = (...args) => { state.copied.push(args); return 0n; };
    assert.throws(() => backend.cursor_hash(), new RegExp(`CopyImage, WinError ${code}`));
    const attempts = [6, 1402, 1414].includes(code) ? 3 : 1;
    assert.equal(state.copied.length, attempts);
    assert.equal(state.cursorReads, attempts);
    assert.equal(state.draws, 0);
    assert.deepEqual(state.destroyed, []);
    assert.deepEqual(state.deleted, []);
  }
});

test('Windows owned snapshots are released on metadata failure', () => {
  const { backend, state } = winCursorBackend();
  state.error = 1402;
  backend.native.cursorImage = () => 0;
  assert.throws(() => backend.cursor_hash(), /GetIconInfo, WinError 1402/);
  assert.deepEqual(state.destroyed, [102n]);
  assert.equal(state.draws, 0);
  assert.deepEqual(state.deletedDcs, []);
});

test('Windows draw errors retain the code from before cleanup and are not retried', () => {
  const { backend, state } = winCursorBackend();
  state.error = 1402;
  let draws = 0;
  backend.native.drawIcon = () => { draws++; return 0; };
  backend.native.destroyCursor = handle => { state.destroyed.push(handle); state.error = 0; return 1; };
  assert.throws(() => backend.cursor_hash(), /DrawIconEx, WinError 1402/);
  assert.equal(draws, 1);
  assert.equal(state.copied.length, 1);
  assert.deepEqual(state.destroyed, [102n]);
});

test('Windows cursor query failure does not acquire or destroy a snapshot', () => {
  const { backend, state } = winCursorBackend();
  state.error = 5;
  backend.native.cursor = () => 0;
  assert.throws(() => backend.cursor_hash(), /GetCursorInfo, WinError 5/);
  assert.deepEqual(state.copied, []);
  assert.deepEqual(state.destroyed, []);
});

test('persistent invalid cursor handles still warn and return null at the public API', async t => {
  const { backend, state } = winCursorBackend();
  const bot = new Rabbit({ backend, platform: 'win32' });
  state.error = 1402;
  backend.native.copyImage = () => 0n;
  const warnings = [];
  t.mock.method(console, 'warn', message => warnings.push(message));
  assert.equal(await bot.mouse_get_cursor_hash(), null);
  assert.equal(state.cursorReads, 3);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /CopyImage, WinError 1402/);
});

test('Windows cursor fallback preserves cancellation', async () => {
  const { bot, backend } = context();
  backend.cursor_id = () => { throw new Error('Unexpected cursor lookup'); };
  bot.cancel();
  await assert.rejects(bot.mouse_get_cursor(), { code: 'cancelled' });
});

function macCursorBackend() {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const state = { pixels: Buffer.from('ff0000ff00800080', 'hex'), hotspot: [1.25, 0.5], image: 105n, released: [], pools: [] };
  let pixels;
  backend.native = {
    poolPush: () => 101n,
    poolPop: pool => state.pools.push(pool),
    getClass: name => { assert.equal(name, 'NSCursor'); return 102n; },
    selector: name => name,
    imageWidth: () => 2,
    imageHeight: () => 1,
    srgb: 106n,
    colorSpace: space => { assert.equal(space, 106n); return 107n; },
    bitmap: (buffer, ...arguments_) => {
      assert.deepEqual(arguments_, [2, 1, 8, 8, 107n, 0x4001]);
      pixels = buffer;
      return 108n;
    },
    drawImage: (context, ...arguments_) => {
      assert.equal(context, 108n);
      assert.deepEqual(arguments_, [0, 0, 2, 1, state.image]);
      state.pixels.copy(pixels);
    },
    release: pointer => state.released.push(pointer),
  };
  backend._message = (result, receiver, selector, arguments_ = []) => {
    if (selector === 'respondsToSelector:') {
      assert.equal(receiver, 102n);
      assert.deepEqual(arguments_, [['pointer', 'currentSystemCursor']]);
      return 1;
    }
    if (selector === 'currentSystemCursor') { assert.equal(receiver, 102n); return 103n; }
    if (selector === 'image') { assert.equal(receiver, 103n); return 104n; }
    assert.equal(selector, 'CGImageForProposedRect:context:hints:');
    assert.equal(receiver, 104n);
    assert.deepEqual(arguments_, [['pointer', null], ['pointer', null], ['pointer', null]]);
    return state.image;
  };
  backend._structure = (receiver, selector, length) => {
    assert.deepEqual([receiver, selector, length], [103n, 'hotSpot', 16]);
    const buffer = Buffer.alloc(16);
    buffer.writeDoubleLE(state.hotspot[0], 0);
    buffer.writeDoubleLE(state.hotspot[1], 8);
    return buffer;
  };
  return { backend, state };
}

test('macOS cursor hash format and native lifetimes', () => {
  const { backend, state } = macCursorBackend();
  const header = Buffer.from('0200000001000000' + '000000000000f43f' + '000000000000e03f', 'hex');
  assert.equal(backend.cursor_hash(), crc32(Buffer.concat([header, state.pixels])));
  assert.deepEqual(state.released, [108n, 107n]);
  assert.deepEqual(state.pools, [101n]);
});

test('macOS cursor hashes depend on pixels and hotspot, not native pointers', () => {
  const { backend, state } = macCursorBackend();
  const original = backend.cursor_hash();
  state.image = 205n;
  assert.equal(backend.cursor_hash(), original);
  state.pixels[0] = 254;
  assert.notEqual(backend.cursor_hash(), original);
  state.pixels[0] = 255;
  state.hotspot[0] = 1.5;
  assert.notEqual(backend.cursor_hash(), original);
});

test('macOS missing cursor APIs and images are explicitly unsupported', () => {
  for (const missing of ['respondsToSelector:', 'currentSystemCursor', 'image', 'CGImageForProposedRect:context:hints:']) {
    const { backend, state } = macCursorBackend();
    const message = backend._message;
    backend._message = (result, receiver, selector, ...arguments_) => selector === missing ? 0n : message(result, receiver, selector, ...arguments_);
    assert.throws(() => backend.cursor_hash(), { code: 'unsupported' });
    assert.deepEqual(state.released, []);
    assert.deepEqual(state.pools, [101n]);
  }
});

test('macOS cursor conversion failures release owned objects', () => {
  for (const [method, released] of [['colorSpace', []], ['bitmap', [107n]]]) {
    const { backend, state } = macCursorBackend();
    backend.native[method] = () => 0n;
    assert.throws(() => backend.cursor_hash(), { code: 'platform_error' });
    assert.deepEqual(state.released, released);
    assert.deepEqual(state.pools, [101n]);
  }
  const { backend, state } = macCursorBackend();
  backend.native.drawImage = () => { throw new Error('drawing failed'); };
  assert.throws(() => backend.cursor_hash(), /drawing failed/);
  assert.deepEqual(state.released, [108n, 107n]);
  assert.deepEqual(state.pools, [101n]);
});

test('macOS invalid cursor sizes are rejected before allocation', () => {
  for (const width of [0, 4097]) {
    const { backend, state } = macCursorBackend();
    backend.native.imageWidth = () => width;
    assert.throws(() => backend.cursor_hash(), { code: 'unsupported' });
    assert.deepEqual(state.released, []);
    assert.deepEqual(state.pools, [101n]);
  }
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

test('macOS denied preflight does not block capture', () => {
  const { backend, state } = macCursorBackend();
  const preflights = [];
  backend.native.inputAccess = () => { preflights.push('input'); return 0; };
  backend.native.captureAccess = () => { preflights.push('capture'); return 0; };
  backend.native.axAccess = () => { preflights.push('ax'); return 0; };
  backend.native.display = () => 1;
  let captures = 0;
  backend.native.capture = display => { assert.equal(display, 1); captures++; return state.image; };
  assert.deepEqual(backend.permissions(), [false, false, false]);
  assert.deepEqual(backend.capture(), { width: 2, height: 1, rgba: state.pixels });
  assert.equal(captures, 1);
  assert.deepEqual(preflights, ['input', 'capture', 'ax']);
  assert.deepEqual(state.released, [108n, 107n, state.image]);
});

test('macOS capture failures are reported after the native attempt', () => {
  const { backend } = macCursorBackend();
  let captures = 0;
  backend.native.captureAccess = () => 0;
  backend.native.display = () => 1;
  backend.native.capture = () => { captures++; return 0n; };
  assert.throws(() => backend.capture(), { code: 'platform_error', message: /CoreGraphics capture returned no image/ });
  assert.equal(captures, 1);
});

test('macOS denied preflight does not block or reject empty window enumeration', () => {
  const { backend, state } = macCursorBackend();
  let enumerations = 0;
  backend.native.axAccess = () => 0;
  backend.native.windowInfo = () => { enumerations++; return 100n; };
  backend.native.arrayCount = () => 0;
  assert.deepEqual(backend.list_windows(), []);
  assert.equal(backend.find_window('missing', ''), null);
  assert.equal(enumerations, 2);
  assert.deepEqual(state.released, [100n, 100n]);
});

test('macOS focused window queries the frontmost application directly', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const calls = [];
  backend._frontmostPid = () => 123;
  backend.native = {
    axAccess: () => 0,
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
  backend.native = { axAccess: () => 0 };
  backend._frontmostPid = () => 0;

  assert.equal(backend.focused_window(), null);
});

test('macOS focused window handles an application without a focused window', () => {
  const { Backend } = require(path.join(path.dirname(__dirname), 'src', 'backends', 'darwin'));
  const backend = Object.create(Backend.prototype);
  const released = [];
  backend._frontmostPid = () => 123;
  backend.native = {
    axAccess: () => 0,
    axApplication() { return 100n; },
    axTimeout() {},
    release(pointer) { released.push(pointer); },
  };
  backend._attribute = () => 0n;

  assert.equal(backend.focused_window(), null);
  assert.deepEqual(released, [100n]);
});

test('macOS native Accessibility denials are not suppressed', () => {
  const { backend } = macCursorBackend();
  const { RabbitError } = require(packagePath);
  const denied = new RabbitError('permission_denied', 'AX read denied');
  const attributes = [];
  backend.native.axAccess = () => 0;
  backend.native.axApplication = () => 100n;
  backend.native.axTimeout = () => {};
  backend._frontmostPid = () => 123;
  backend._attribute = (pointer, name) => { attributes.push([pointer, name]); throw denied; };
  assert.throws(() => backend.focused_window(), error => error === denied);
  assert.throws(() => backend.window_rect({ pointer: 200n }), error => error === denied);
  assert.deepEqual(attributes, [[100n, 'AXFocusedWindow'], [200n, 'AXPosition']]);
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