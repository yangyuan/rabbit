'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const { Rabbit } = require('../src/controller');
const { RabbitError } = require('../src/contracts');

function context(error, platform = 'win32') {
  const calls = [], warnings = [];
  const backend = Object.fromEntries([
    'keep_awake', 'press', 'input', 'press_native', 'screen', 'permissions', 'move',
    'position', 'click', 'scroll', 'capture', 'list_windows', 'find_window',
    'focused_window', 'window_rect', 'cursor_id', 'cursor_hash',
  ].map(name => [name, (...args) => { calls.push([name, ...args]); if (error) throw error; }]));
  const bot = new Rabbit({ backend, platform });
  bot._warnings.warn = (...args) => warnings.push(args);
  return { bot, backend, calls, warnings };
}

test('all public desktop calls return documented fallbacks on both platforms', async () => {
  const cases = [
    ['keep_awake', [], undefined], ['press', ['A'], undefined], ['input', ['abc'], undefined],
    ['keyboard_press_native', [65], undefined], ['keyboard_press_vkey', [65], undefined],
    ['screen', [], null], ['dimensions', [], null], ['permissions', [], [false, false, false]],
    ['moveto', [1, 1], undefined], ['position', [], null], ['click', [], undefined],
    ['doubleclick', [], undefined], ['rightclick', [], undefined], ['scroll', [1], undefined],
    ['screenshot', [], null], ['findcolor', [0xff0000, 0, 0, 1, 1, 0], [-1, -1]],
    ['window_list', [], []], ['window_find', ['Document'], 0], ['window_focused', [], 0],
    ['window_rect', [1], null], ['window_release', [2], undefined],
    ['mouse_get_cursor_id', [], 0], ['mouse_get_cursor_hash', [], null],
    ['mouse_get_cursor', [], null], ['system_hotkey', [0, 0, 0], undefined],
  ];
  for (const platform of ['win32', 'darwin']) {
    for (const [name, args, expected] of cases) {
      const { bot, warnings } = context(new RabbitError('platform_error', 'Native failure'), platform);
      bot._windows.set(1, {});
      assert.deepEqual(await bot[name](...args), expected, `${platform}:${name}`);
      assert.equal(bot._pending, 0);
      if (name !== 'mouse_get_cursor_id' || platform === 'win32') assert.equal(warnings.length, 1, name);
    }
  }
});

test('OS failure categories warn rather than rejecting', async () => {
  const errors = ['platform_error', 'permission_denied', 'unsupported', 'stale_window', 'timeout']
    .map(code => new RabbitError(code, 'Unavailable'));
  errors.push(Object.assign(new Error('Cannot capture'), { code: 'EIO', errno: -5 }));
  errors.push(Object.assign(new Error('Native call failed'), { code: 'ERR_FFI_CALL_FAILED' }));
  for (const error of errors) {
    const { bot, warnings } = context(error);
    assert.equal(await bot.mouse_get_cursor_hash(), null);
    assert.equal(warnings.length, 1);
  }
});

test('unavailable cursor hash is not zero and subsequent polls recover normally', async () => {
  const { bot, backend, warnings } = context();
  let polls = 0;
  backend.cursor_hash = () => {
    if (++polls === 1) throw new RabbitError('platform_error', 'DrawIconEx failed (WinError 6)');
    return polls === 2 ? 0 : 2253111864;
  };
  assert.equal(await bot.mouse_get_cursor_hash(), null);
  assert.equal(await bot.mouse_get_cursor_hash(), 0);
  assert.equal(await bot.mouse_get_cursor_hash(), 2253111864);
  assert.match(warnings[0][1].message, /WinError 6/);
  backend.cursor_id = () => 42;
  assert.equal(await bot.mouse_get_cursor(), 42);
  assert.equal(polls, 3);
});

test('failure aborts dependent work without retries or fabricated geometry', async () => {
  const { bot, backend, calls } = context(new RabbitError('permission_denied', 'Input denied'));
  await bot.input('abc');
  assert.deepEqual(calls, [['input', 'a']]);
  calls.length = 0;
  await bot.doubleclick();
  assert.deepEqual(calls, [['click', 'left', 2]]);

  calls.length = 0;
  bot.coordinate_mode('native');
  await bot.moveto(1, 1);
  assert.deepEqual(calls, [['screen']]);
  calls.length = 0;
  backend.screen = () => ({ width: 0, height: 0, pixel_width: 0, pixel_height: 0 });
  await bot.moveto(1, 1);
  assert.deepEqual(calls, []);
  assert.equal(await bot.position(), null);
  assert.deepEqual(await bot.findcolor(0, 0, 0, 1, 1, 0), [-1, -1]);
  assert.equal(await bot.screenshot(), null);
});

test('invalid captures and stale windows use the appropriate public defaults', async () => {
  const { bot, backend } = context();
  backend.screen = () => ({ width: 1, height: 1, pixel_width: 1, pixel_height: 1 });
  backend.capture = () => ({ width: 1, height: 1, rgba: Buffer.alloc(0) });
  assert.equal(await bot.screenshot(), null);
  assert.deepEqual(await bot.findcolor(0, 0, 0, 1, 1, 0), [-1, -1]);
  assert.equal(await bot.window_rect(1), null);
  assert.equal(await bot.window_release(1), undefined);
});

test('mutable failure defaults are fresh for each call', async () => {
  const { bot } = context(new RabbitError('platform_error', 'Unavailable'));
  const first = await bot.window_list();
  first.push({ id: 123 });
  assert.deepEqual(await bot.window_list(), []);
  const match = await bot.findcolor(0, 0, 0, 1, 1, 0);
  match[0] = 100;
  assert.deepEqual(await bot.findcolor(0, 0, 0, 1, 1, 0), [-1, -1]);
});

test('programming, validation and unknown errors stay explicit', async () => {
  for (const error of [new TypeError('Bug'), new ReferenceError('Missing'), new Error('Unexpected'),
    new RabbitError('invalid_argument', 'Bad input'), new RabbitError('unknown', 'Unknown')]) {
    const { bot, warnings } = context(error);
    await assert.rejects(bot.mouse_get_cursor_hash(), actual => actual === error);
    assert.equal(warnings.length, 0);
  }
  const { bot, calls, warnings } = context();
  await assert.rejects(bot.click('invalid'), { code: 'invalid_argument' });
  await assert.rejects(bot.press(), { code: 'invalid_argument' });
  assert.deepEqual(calls, []);
  assert.deepEqual(warnings, []);
});

test('cancellation takes precedence over an operational failure', async () => {
  const { bot, backend, warnings } = context();
  backend.cursor_hash = () => { bot.cancel(); throw new RabbitError('platform_error', 'Native failure during stop'); };
  await assert.rejects(bot.mouse_get_cursor_hash(), { code: 'cancelled' });
  await assert.rejects(bot.system_hotkey(0, 0, 0), { code: 'cancelled' });
  assert.equal(warnings.length, 0);
});

test('native cleanup and operation bookkeeping finish before warning', async () => {
  const { bot, backend } = context();
  let released = false;
  backend.cursor_hash = () => {
    try { throw new RabbitError('platform_error', 'Drawing failed'); }
    finally { released = true; }
  };
  bot._warnings.warn = () => { assert.equal(released, true); assert.equal(bot._pending, 0); };
  assert.equal(await bot.mouse_get_cursor_hash(), null);
});

test('power cleanup failures do not break cancel, reset or disabling', async () => {
  const { bot, backend } = context();
  const resource = { release() { throw new RabbitError('platform_error', 'Cannot release'); } };
  backend.keep_awake = () => resource;
  await bot.keep_awake();
  bot.cancel();
  assert.equal(bot._cancelled, true);
  assert.equal(bot._awakeRequest, resource);
  await bot.keep_awake(false);
  bot.reset();
  assert.equal(bot._cancelled, false);
  assert.equal(bot._awakeRequest, resource);
  resource.release = () => {};
  await bot.keep_awake(false);
  assert.equal(bot._awakeRequest, null);
});

test('window cleanup failures do not mask cancellation or skip later resources', async () => {
  const { bot, backend } = context();
  let released = 0;
  backend.list_windows = () => {
    bot.cancel();
    return [
      { window: { release() { throw new RabbitError('platform_error', 'Cannot release'); } } },
      { window: { release() { released++; } } },
    ];
  };
  await assert.rejects(bot.window_list(), { code: 'cancelled' });
  assert.equal(released, 1);
});

test('reset retries failed window releases while still resetting controls', async () => {
  const { bot } = context();
  const window = { release() { throw new RabbitError('platform_error', 'Cannot release'); } };
  bot._windows.set(1, window);
  bot.cancel();
  bot.reset();
  assert.equal(bot._cancelled, false);
  assert.equal(bot._windows.get(1), window);
  window.release = () => {};
  bot.reset();
  assert.equal(bot._windows.size, 0);
});

test('warnings are throttled without losing native error details', async t => {
  const output = [];
  t.mock.method(console, 'warn', message => output.push(message));
  let now = 0;
  const bot = new Rabbit({ platform: 'win32', backend: {
    cursor_hash() { throw new RabbitError('platform_error', `DrawIconEx (WinError ${now === 1 ? 8 : 6})`); },
  } });
  bot._warnings._clock = () => now;
  for (now of [0, 1, 5000]) assert.equal(await bot.mouse_get_cursor_hash(), null);
  assert.equal(output.length, 2);
  assert.ok(output.every(message => message.includes('mouse_get_cursor_hash') && message.includes('WinError 6')));
  assert.equal(bot._warnings._times.size, 1);
});

test('a failed warning output stream does not terminate the call', async t => {
  t.mock.method(console, 'warn', () => { throw new Error('Closed output'); });
  const bot = new Rabbit({ platform: 'win32', backend: {
    cursor_hash() { throw new RabbitError('platform_error', 'Unavailable'); },
  } });
  assert.equal(await bot.mouse_get_cursor_hash(), null);
});

test('cleanup failure does not hide an original programming error', async () => {
  const { bot, backend, warnings } = context();
  const current = { release() { throw new TypeError('Programming error'); } };
  let releases = 0;
  const candidate = { release() { releases++; throw new RabbitError('platform_error', 'Cleanup failed'); } };
  backend.keep_awake = () => current;
  await bot.keep_awake();
  backend.keep_awake = () => candidate;
  await assert.rejects(bot.keep_awake(true, false), TypeError);
  assert.equal(releases, 1);
  assert.equal(warnings.length, 1);
  assert.equal(bot._awakeRequest, current);
  current.release = () => {};
  await bot.keep_awake(false);
});