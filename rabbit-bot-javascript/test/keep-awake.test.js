'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const { Rabbit } = require('../src/controller');
const { RabbitError } = require('../src/contracts');
const { Backend: WinBackend } = require('../src/backends/win32');
const { Backend: MacBackend } = require('../src/backends/darwin');

function context(platform = 'win32') {
  const requests = [];
  const backend = {
    keep_awake(display) {
      const request = { display, releases: 0, release() { this.releases++; } };
      requests.push(request);
      return request;
    },
  };
  return { bot: new Rabbit({ platform, backend }), backend, requests };
}

test('keep_awake defaults, idempotency, updates and disable work on both platforms', async () => {
  for (const platform of ['win32', 'darwin']) {
    const { bot, requests } = context(platform);
    assert.equal(await bot.keep_awake(), undefined);
    await bot.keep_awake();
    assert.equal(requests.length, 1);
    assert.equal(requests[0].display, true);
    assert.equal(bot._pending, 0);
    await bot.keep_awake(true, false);
    assert.deepEqual(requests.map(item => [item.display, item.releases]), [[true, 1], [false, 0]]);
    await bot.keep_awake(false);
    await bot.keep_awake(false);
    assert.equal(requests[1].releases, 1);
  }
});

test('disabling does not initialize a backend, even when cancelled', async () => {
  const bot = new Rabbit({ platform: 'unsupported' });
  await bot.keep_awake(false);
  bot.cancel();
  await bot.keep_awake(false);
  bot.reset();
  assert.equal(bot._backend, null);
  assert.equal(await bot.keep_awake(), undefined);
});

test('boolean and arity validation happens before native calls', async () => {
  const { bot, requests } = context();
  for (const value of [null, 0, 1, 'true', {}]) {
    await assert.rejects(bot.keep_awake(value), { code: 'invalid_argument' });
    await assert.rejects(bot.keep_awake(false, value), { code: 'invalid_argument' });
  }
  await assert.rejects(bot.keep_awake(true, true, true), { code: 'invalid_argument' });
  assert.equal(requests.length, 0);
});

test('cancel and reset release only their own power requests', async () => {
  const { bot, requests } = context();
  const other = context();
  await bot.keep_awake();
  await other.bot.keep_awake();
  bot.cancel();
  assert.equal(requests[0].releases, 1);
  assert.equal(other.requests[0].releases, 0);
  await bot.keep_awake(false);
  await assert.rejects(bot.keep_awake(), { code: 'cancelled' });
  bot.reset();
  await bot.keep_awake();
  bot.reset();
  assert.equal(requests[1].releases, 1);
  other.bot.reset();
  assert.equal(other.requests[0].releases, 1);
});

test('disable bypasses paused operations and invalidates previously queued enables', async () => {
  const { bot, requests } = context();
  await bot.keep_awake();
  bot.pause();
  const sleeping = bot.sleep(0);
  const enabling = bot.keep_awake(true, false);
  assert.equal(requests[0].releases, 0);
  await bot.keep_awake(false);
  assert.equal(requests[0].releases, 1);
  bot.resume();
  await Promise.all([sleeping, enabling]);
  assert.equal(requests.length, 1);
});

test('disable and cancel release a request returned by in-flight acquisition', async () => {
  for (const cancel of [false, true]) {
    const { bot, backend } = context();
    let started, finish;
    const acquired = new Promise(resolve => { started = resolve; });
    const request = { releases: 0, release() { this.releases++; } };
    backend.keep_awake = () => {
      started();
      return new Promise(resolve => { finish = resolve; });
    };
    const pending = bot.keep_awake();
    await acquired;
    assert.throws(() => bot.reset(), { code: 'invalid_argument' });
    const settled = cancel ? assert.rejects(pending, { code: 'cancelled' }) : pending;
    if (cancel) bot.cancel();
    else await bot.keep_awake(false);
    finish(request);
    await settled;
    assert.equal(request.releases, 1);
    assert.equal(bot._awakeRequest, null);
    assert.equal(bot._pending, 0);
  }
});

test('cancellation between the initial checkpoint and enable still rejects', async () => {
  const { bot, requests } = context();
  const checkpoint = bot._checkpoint.bind(bot);
  let first = true;
  bot._checkpoint = async () => {
    await checkpoint();
    if (first) { first = false; bot.cancel(); }
  };
  await assert.rejects(bot.keep_awake(), { code: 'cancelled' });
  assert.equal(requests.length, 0);
});

test('a request installed before the post-acquisition pause can be disabled', async () => {
  const { bot, backend, requests } = context();
  let installed;
  const ready = new Promise(resolve => { installed = resolve; });
  const checkpoint = bot._checkpoint.bind(bot), create = backend.keep_awake;
  backend.keep_awake = display => { bot.pause(); return create(display); };
  bot._checkpoint = async () => {
    if (bot._awakeRequest) installed();
    await checkpoint();
  };
  const pending = bot.keep_awake();
  await ready;
  await bot.keep_awake(false);
  assert.equal(requests[0].releases, 1);
  bot.resume();
  await pending;
});

test('failed updates retain existing requests and failed cleanup can retry', async () => {
  const { bot, backend, requests } = context();
  await bot.keep_awake();
  backend.keep_awake = () => { throw new RabbitError('platform_error', 'Acquisition failed'); };
  assert.equal(await bot.keep_awake(true, false), undefined);
  assert.equal(requests[0].releases, 0);
  requests[0].release = () => { throw new RabbitError('platform_error', 'Release failed'); };
  assert.equal(await bot.keep_awake(false), undefined);
  assert.equal(bot._awakeRequest, requests[0]);
  requests[0].release = () => {};
  await bot.keep_awake(false);
  assert.equal(bot._awakeRequest, null);
});

function windows() {
  const backend = Object.create(WinBackend.prototype);
  const state = { set: [], cleared: [], closed: [] };
  backend.native = {
    ffi: { getRawPointer: () => 1000n },
    powerCreate: buffer => {
      assert.equal(buffer.readUInt32LE(0), 0);
      assert.equal(buffer.readUInt32LE(4), 1);
      assert.equal(buffer.readBigUInt64LE(8), 1032n);
      assert.equal(buffer.toString('utf16le', 32), 'Rabbit desktop automation\0');
      return 101n;
    },
    powerSet: (handle, kind) => { state.set.push([handle, kind]); return 1; },
    powerClear: (handle, kind) => { state.cleared.push([handle, kind]); return 1; },
    closeHandle: handle => { state.closed.push(handle); return 1; },
  };
  return { backend, state };
}

test('Windows uses handle-based system and optional display requests with idempotent cleanup', () => {
  for (const display of [true, false]) {
    const { backend, state } = windows();
    const request = backend.keep_awake(display);
    assert.deepEqual(state.set, display ? [[101n, 1], [101n, 0]] : [[101n, 1]]);
    request.release();
    request.release();
    assert.deepEqual(state.cleared, [...state.set].reverse());
    assert.deepEqual(state.closed, [101n]);
  }
});

test('Windows invalid handles and partial acquisitions are cleaned up correctly', () => {
  for (const handle of [0n, 0xffffffffffffffffn]) {
    const { backend, state } = windows();
    backend.native.powerCreate = () => handle;
    assert.throws(() => backend.keep_awake(true), { code: 'platform_error' });
    assert.deepEqual(state.set, []);
    assert.deepEqual(state.closed, []);
  }
  const { backend, state } = windows();
  backend.native.powerSet = (handle, kind) => kind === 1 ? 1 : 0;
  assert.throws(() => backend.keep_awake(true), { code: 'platform_error' });
  assert.deepEqual(state.cleared, [[101n, 1]]);
  assert.deepEqual(state.closed, [101n]);
});

test('Windows failed handle cleanup can retry without clearing requests twice', () => {
  const { backend, state } = windows();
  const request = backend.keep_awake(true);
  const close = backend.native.closeHandle;
  backend.native.closeHandle = () => 0;
  assert.throws(() => request.release(), { code: 'platform_error' });
  backend.native.closeHandle = close;
  request.release();
  assert.deepEqual(state.cleared, [[101n, 0], [101n, 1]]);
  assert.deepEqual(state.closed, [101n]);
});

function mac() {
  const backend = Object.create(MacBackend.prototype);
  const state = { strings: new Map(), types: [], released: [] };
  let nextString = 200n;
  backend.native = {
    stringCreate: (allocator, value) => { state.strings.set(++nextString, value); return nextString; },
    release: pointer => state.strings.delete(pointer),
    powerCreate: (type, level, reason, identifier) => {
      assert.equal(level, 255);
      assert.equal(state.strings.get(reason), 'Rabbit desktop automation');
      assert.equal(identifier.length, 4);
      state.types.push(state.strings.get(type));
      identifier.writeUInt32LE(100 + state.types.length);
      return 0;
    },
    powerRelease: identifier => { state.released.push(identifier); return 0; },
  };
  return { backend, state };
}

test('macOS uses system and optional display assertions and frees temporary CF strings', () => {
  for (const display of [true, false]) {
    const { backend, state } = mac();
    const request = backend.keep_awake(display);
    assert.deepEqual(state.types, display ? ['PreventUserIdleSystemSleep', 'PreventUserIdleDisplaySleep'] : ['PreventUserIdleSystemSleep']);
    assert.equal(state.strings.size, 0);
    request.release();
    request.release();
    assert.deepEqual(state.released, display ? [102, 101] : [101]);
  }
});

test('macOS rolls back partial acquisition and retries only failed releases', () => {
  const first = mac();
  const create = first.backend.native.powerCreate;
  first.backend.native.powerCreate = (...args) => first.state.types.length ? 1 : create(...args);
  assert.throws(() => first.backend.keep_awake(true), { code: 'platform_error' });
  assert.deepEqual(first.state.released, [101]);
  assert.equal(first.state.strings.size, 0);

  const { backend, state } = mac();
  const request = backend.keep_awake(true);
  const release = backend.native.powerRelease;
  backend.native.powerRelease = identifier => { release(identifier); return identifier === 102 ? 1 : 0; };
  assert.throws(() => request.release(), { code: 'platform_error' });
  backend.native.powerRelease = release;
  request.release();
  assert.deepEqual(state.released, [102, 101, 102]);
});