'use strict';

const { performance } = require('node:perf_hooks');
const { RabbitError, arity, text, number, integer, keyChord } = require('./contracts');
const { WarningLog, operationalError, recover, recoverSync } = require('./errors');
const images = require('./images');

class Rabbit {
  constructor({ backend = null, platform = process.platform } = {}) {
    this.platform = platform;
    this._backend = backend;
    this._tail = Promise.resolve();
    this._pending = 0;
    this._paused = false;
    this._cancelled = false;
    this._mode = 'normalized';
    this._waiters = new Set();
    this._windows = new Map();
    this._nextWindow = 1;
    this._awakeRequest = null;
    this._awakeDisplay = null;
    this._awakeGeneration = 0;
    this._warnings = new WarningLog();
  }

  _platform() {
    if (!this._backend) {
      if (!['win32', 'darwin'].includes(this.platform)) throw new RabbitError('unsupported', 'Rabbit supports Windows and macOS');
      const { Backend } = require(`./backends/${this.platform}`);
      this._backend = new Backend();
    }
    return this._backend;
  }

  _notify() {
    for (const resolve of [...this._waiters]) resolve();
  }

  _wait(milliseconds) {
    return new Promise(resolve => {
      let timer;
      const finish = () => {
        if (timer !== undefined) clearTimeout(timer);
        this._waiters.delete(finish);
        resolve();
      };
      this._waiters.add(finish);
      if (Number.isFinite(milliseconds)) timer = setTimeout(finish, milliseconds);
    });
  }

  pause() { arity(arguments, 0); this._paused = true; this._notify(); }
  resume() { arity(arguments, 0); this._paused = false; this._notify(); }
  cancel() {
    arity(arguments, 0);
    this._cancelled = true;
    try { this._releaseKeepAwake(); }
    finally { this._notify(); }
  }

  reset() {
    arity(arguments, 0);
    if (this._pending) throw new RabbitError('invalid_argument', 'Cancel and await active operations before resetting');
    this._releaseKeepAwake();
    for (const [reference, window] of this._windows) {
      if (this._releaseResource(window, 'reset')) this._windows.delete(reference);
    }
    this._mode = 'normalized';
    this._paused = this._cancelled = false;
    this._tail = Promise.resolve();
  }

  coordinate_mode(mode) {
    arity(arguments, 0, 1);
    if (mode !== undefined) {
      text(mode, 'mode');
      if (!['normalized', 'native'].includes(mode)) throw new RabbitError('invalid_argument', 'Coordinate mode must be normalized or native');
      if (this._pending) throw new RabbitError('invalid_argument', 'Cannot change coordinates during an operation');
      this._mode = mode;
    }
    return this._mode;
  }

  capability(name) {
    arity(arguments, 1);
    text(name, 'capability');
    const supported = ['input', 'capture', 'windows', 'normalized_dpi', 'native_dpi', 'cancellation'];
    if (this.platform === 'win32') supported.push('vkey', 'cursor_id', 'cursor_hash');
    if (this.platform === 'darwin') supported.push('cursor_hash');
    return ['win32', 'darwin'].includes(this.platform) && supported.includes(name);
  }

  log(message) { arity(arguments, 1); console.log(text(message)); }

  async _checkpoint() {
    while (this._paused && !this._cancelled) await this._wait(Infinity);
    if (this._cancelled) throw new RabbitError('cancelled', 'Execution cancelled; reset the idle context before another run');
  }

  _operation(action) {
    this._pending++;
    const task = this._tail.then(async () => {
      await this._checkpoint();
      return action();
    }).finally(() => { this._pending--; });
    this._tail = task.catch(() => {});
    return task;
  }

  async _native(method, ...arguments_) {
    await this._checkpoint();
    const result = await this._platform()[method](...arguments_);
    try { await this._checkpoint(); }
    catch (error) {
      if (method === 'list_windows') {
        for (const entry of result) this._releaseResource(entry.window, 'window_release');
      } else this._releaseResource(result, method);
      throw error;
    }
    return result;
  }

  _releaseResource(resource, operation) {
    try { resource?.release?.(); }
    catch (error) {
      const failure = operationalError(error);
      if (!failure) throw error;
      this._warnings.warn(operation, failure);
      return false;
    }
    return true;
  }

  _releaseKeepAwake() {
    // Never queue cleanup behind paused or cancelled desktop operations.
    this._awakeGeneration++;
    if (!this._awakeRequest) return;
    this._awakeDisplay = null;
    if (!this._releaseResource(this._awakeRequest, 'keep_awake')) return;
    this._awakeRequest = null;
    this._awakeDisplay = null;
  }

  async keep_awake(enabled = true, display = true) {
    arity(arguments, 0, 2);
    if (typeof enabled !== 'boolean' || typeof display !== 'boolean') throw new RabbitError('invalid_argument', 'enabled and display must be booleans');
    if (!enabled) { this._releaseKeepAwake(); return; }
    if (!['win32', 'darwin'].includes(this.platform)) throw new RabbitError('unsupported', 'Keeping awake requires Windows or macOS');
    const generation = this._awakeGeneration;
    return this._operation(async () => {
      if (generation !== this._awakeGeneration) {
        await this._checkpoint();
        return;
      }
      if (this._awakeRequest && this._awakeDisplay === display) return;
      let request;
      try {
        // Install before the post-call checkpoint, so disabling while paused
        // can release the request without waiting for resume.
        request = await this._platform().keep_awake(display);
        if (generation === this._awakeGeneration && !this._cancelled) {
          this._awakeDisplay = null;
          this._awakeRequest?.release();
          this._awakeRequest = request;
          this._awakeDisplay = display;
          request = null;
        }
      } finally {
        // Cleanup must not replace the error that aborted installation.
        this._releaseResource(request, 'keep_awake');
      }
      await this._checkpoint();
    });
  }

  async sleep(milliseconds) {
    arity(arguments, 1);
    let remaining = integer(milliseconds, 'milliseconds', 0, 86400000);
    return this._operation(async () => {
      while (remaining > 0) {
        await this._checkpoint();
        const started = performance.now();
        await this._wait(remaining);
        remaining = Math.max(0, remaining - (performance.now() - started));
      }
      await this._checkpoint();
    });
  }

  async press(key) {
    arity(arguments, 1);
    const chord = keyChord(key, this.platform);
    return this._operation(() => this._native('press', chord));
  }

  async input(value) {
    arity(arguments, 1);
    text(value);
    return this._operation(async () => {
      for (const character of value) {
        await this._native('input', character);
        await new Promise(resolve => setImmediate(resolve));
      }
      await this._checkpoint();
    });
  }

  async keyboard_press_native(code) {
    arity(arguments, 1);
    code = integer(code, 'keycode', this.platform === 'win32' ? 1 : 0, this.platform === 'win32' ? 254 : 127);
    return this._operation(() => this._native('press_native', code));
  }

  async keyboard_press_vkey(code) {
    arity(arguments, 1);
    if (this.platform !== 'win32') throw new RabbitError('unsupported', 'Windows virtual keys are not macOS keycodes');
    return this.keyboard_press_native(code);
  }

  async _screen() {
    const display = await this._native('screen');
    if (![display.width, display.height, display.pixel_width, display.pixel_height].every(value => Number.isInteger(value) && value > 0)) {
      throw new RabbitError('platform_error', 'Invalid display dimensions');
    }
    return display;
  }

  async screen() {
    arity(arguments, 0);
    return this._operation(async () => {
      const display = await this._screen();
      return [display.width, display.height, display.pixel_width, display.pixel_height];
    });
  }

  async dimensions() {
    arity(arguments, 0);
    return this._operation(async () => {
      const display = await this._screen();
      return this._mode === 'native' ? [display.pixel_width, display.pixel_height] : [display.width, display.height];
    });
  }

  async permissions() { arity(arguments, 0); return this._operation(() => this._native('permissions')); }

  async moveto(x, y) {
    arity(arguments, 2);
    x = number(x, 'x', -32768, 32768);
    y = number(y, 'y', -32768, 32768);
    return this._operation(async () => {
      const display = await this._screen();
      if (this._mode === 'native') { x *= display.width / display.pixel_width; y *= display.height / display.pixel_height; }
      if (x < 0 || y < 0 || x >= display.width || y >= display.height) throw new RabbitError('unsupported', 'This version supports the primary display only');
      await this._native('move', x, y);
    });
  }

  async position() {
    arity(arguments, 0);
    return this._operation(async () => {
      let [x, y] = await this._native('position');
      const display = await this._screen();
      if (this._mode === 'native') { x *= display.pixel_width / display.width; y *= display.pixel_height / display.height; }
      return [x, y];
    });
  }

  async _click(button, count) {
    text(button, 'button');
    if (!['left', 'right', 'middle'].includes(button)) throw new RabbitError('invalid_argument', 'Mouse button must be left, right, or middle');
    return this._operation(() => this._native('click', button, count));
  }

  async click(button = 'left') { arity(arguments, 0, 1); return this._click(button, 1); }
  async doubleclick() { arity(arguments, 0); return this._click('left', 2); }
  async rightclick() { arity(arguments, 0); return this._click('right', 1); }

  async scroll(vertical, horizontal = 0) {
    arity(arguments, 1, 2);
    vertical = number(vertical, 'vertical', -10000, 10000);
    horizontal = number(horizontal, 'horizontal', -10000, 10000);
    return this._operation(() => this._native('scroll', horizontal, vertical));
  }

  async _capture() {
    const frame = await this._native('capture');
    const display = await this._screen();
    const width = this._mode === 'native' ? display.pixel_width : display.width;
    const height = this._mode === 'native' ? display.pixel_height : display.height;
    const normalized = await images.normalize(frame, width, height);
    await this._checkpoint();
    return normalized;
  }

  async screenshot() {
    arity(arguments, 0);
    return this._operation(async () => {
      const frame = await this._capture();
      return [frame.width, frame.height, frame.rgba];
    });
  }

  async findcolor(color, x, y, width, height, tolerance, adaptive = false) {
    arity(arguments, 6, 7);
    color = integer(color, 'color', 0, 0xffffff);
    x = integer(x, 'x', 0, 32767); y = integer(y, 'y', 0, 32767);
    width = integer(width, 'width', 1, 32768); height = integer(height, 'height', 1, 32768);
    tolerance = number(tolerance, 'tolerance', 0, 1);
    if (typeof adaptive !== 'boolean') throw new RabbitError('invalid_argument', 'adaptive must be a boolean');
    if (adaptive && color === 0) throw new RabbitError('invalid_argument', 'Adaptive matching requires a non-black reference color');
    return this._operation(async () => images.findColor(await this._capture(), color, x, y, width, height, tolerance, () => this._checkpoint(), adaptive));
  }

  _remember(window) {
    if (!window) return 0;
    if (this._windows.size >= 4096 || this._nextWindow >= Number.MAX_SAFE_INTEGER) {
      this._releaseResource(window, 'window_release');
      throw new RabbitError('invalid_argument', 'Release unused window references');
    }
    const reference = this._nextWindow++;
    this._windows.set(reference, window);
    return reference;
  }

  async window_list() {
    arity(arguments, 0);
    return this._operation(async () => {
      const windows = await this._native('list_windows');
      const created = [];
      try {
        if (this._windows.size + windows.length > 4096 || this._nextWindow + windows.length > Number.MAX_SAFE_INTEGER) {
          throw new RabbitError('invalid_argument', 'Release unused window references before listing more windows');
        }
        return windows.map(window => {
          const reference = this._remember(window.window);
          created.push(reference);
          return { id: reference, title: window.title, pid: window.pid, bundle_id: window.bundle_id ?? null };
        });
      } catch (error) {
        for (const reference of created) this._windows.delete(reference);
        for (const entry of windows) this._releaseResource(entry.window, 'window_release');
        throw error;
      }
    });
  }

  async window_find(title = '', class_name = '', bundle_id = '') {
    arity(arguments, 0, 3);
    text(title, 'title'); text(class_name, 'class_name'); text(bundle_id, 'bundle_id');
    if (!(title || class_name || bundle_id) || [title, class_name, bundle_id].some(value => value.includes('\0'))) {
      throw new RabbitError('invalid_argument', 'Provide at least one window selector without null characters');
    }
    if (bundle_id && this.platform !== 'darwin') throw new RabbitError('unsupported', 'Bundle ID selectors are macOS-specific');
    if (class_name && this.platform !== 'win32') throw new RabbitError('unsupported', 'Window class selectors are Windows-specific');
    return this._operation(async () => this._remember(await this._native('find_window', title, class_name, bundle_id)));
  }

  async window_focused() {
    arity(arguments, 0);
    return this._operation(async () => this._remember(await this._native('focused_window')));
  }

  async window_rect(reference) {
    arity(arguments, 1);
    reference = integer(reference, 'reference', 1, Number.MAX_SAFE_INTEGER);
    return this._operation(async () => {
      if (!this._windows.has(reference)) throw new RabbitError('stale_window', 'Unknown or released window reference');
      let [x, y, width, height] = await this._native('window_rect', this._windows.get(reference));
      if (this._mode === 'native') {
        const display = await this._screen();
        x *= display.pixel_width / display.width; width *= display.pixel_width / display.width;
        y *= display.pixel_height / display.height; height *= display.pixel_height / display.height;
      }
      return [x, y, width, height];
    });
  }

  async window_release(reference) {
    arity(arguments, 1);
    reference = integer(reference, 'reference', 1, Number.MAX_SAFE_INTEGER);
    return this._operation(() => {
      if (!this._windows.has(reference)) throw new RabbitError('stale_window', 'Unknown or released window reference');
      this._windows.get(reference).release?.();
      this._windows.delete(reference);
    });
  }

  async mouse_get_cursor_id() {
    arity(arguments, 0);
    return this._operation(() => this.platform === 'win32' ? this._native('cursor_id') : 0);
  }

  async mouse_get_cursor() {
    arity(arguments, 0);
    if (this.platform !== 'win32') throw new RabbitError('unsupported', 'Legacy cursor ID-or-hash lookup is Windows-specific');
    return this._operation(async () => {
      const identifier = await this._native('cursor_id');
      return identifier || this._native('cursor_hash');
    });
  }
  async mouse_get_cursor_hash() {
    arity(arguments, 0);
    if (!['win32', 'darwin'].includes(this.platform)) throw new RabbitError('unsupported', 'Cursor image hashes require Windows or macOS');
    return this._operation(() => this._native('cursor_hash'));
  }
  async system_hotkey() { arity(arguments, 3); throw new RabbitError('unsupported', 'Global hotkeys are not supported in this bot version'); }
}

// Only public methods recover. Internal failures must unwind before a default
// is returned, preventing dependent actions from using fabricated geometry/data.
const defaults = {
  keep_awake: () => undefined, sleep: () => undefined, press: () => undefined,
  input: () => undefined, keyboard_press_native: () => undefined, keyboard_press_vkey: () => undefined,
  screen: () => null, dimensions: () => null, permissions: () => [false, false, false],
  moveto: () => undefined, position: () => null, click: () => undefined,
  doubleclick: () => undefined, rightclick: () => undefined, scroll: () => undefined,
  screenshot: () => null, findcolor: () => [-1, -1], window_list: () => [],
  window_find: () => 0, window_focused: () => 0, window_rect: () => null,
  window_release: () => undefined, mouse_get_cursor_id: () => 0,
  mouse_get_cursor: () => null, mouse_get_cursor_hash: () => null, system_hotkey: () => undefined,
};
for (const [name, fallback] of Object.entries(defaults)) {
  Rabbit.prototype[name] = recover(Rabbit.prototype[name], name, fallback);
}
Rabbit.prototype.log = recoverSync(Rabbit.prototype.log, 'log', () => undefined);

module.exports = { Rabbit };