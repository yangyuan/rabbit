'use strict';

class RabbitError extends Error {
  constructor(code, message) {
    super(`${code}: ${message}`);
    this.name = 'RabbitError';
    this.code = code;
  }
}

function arity(values, minimum, maximum = minimum) {
  if (values.length < minimum || values.length > maximum) {
    throw new RabbitError('invalid_argument', 'Wrong number of arguments');
  }
}

function text(value, name = 'text') {
  if (typeof value !== 'string') throw new RabbitError('invalid_argument', `${name} must be a string`);
  for (const character of value) {
    const code = character.codePointAt(0);
    if (code >= 0xd800 && code <= 0xdfff) throw new RabbitError('invalid_argument', `${name} must contain valid Unicode`);
  }
  return value;
}

function number(value, name, minimum, maximum) {
  if (typeof value === 'bigint' && value >= BigInt(Number.MIN_SAFE_INTEGER) && value <= BigInt(Number.MAX_SAFE_INTEGER)) value = Number(value);
  if (typeof value !== 'number' || !Number.isFinite(value) || value < minimum || value > maximum) {
    throw new RabbitError('invalid_argument', `${name} must be a finite number in range`);
  }
  return value;
}

function integer(value, name, minimum, maximum) {
  const result = number(value, name, minimum, maximum);
  if (!Number.isSafeInteger(result)) throw new RabbitError('invalid_argument', `${name} must be a safe integer`);
  return result;
}

function keyChord(value, platform) {
  let key = text(value, 'key');
  if (!key) throw new RabbitError('invalid_argument', 'A key is required');
  const result = { shift: false, control: false, alt: false, meta: false };
  const aliases = {
    ctrl: 'control', control: 'control', shift: 'shift', alt: 'alt', option: 'alt',
    meta: 'meta', cmd: 'meta', command: 'meta', win: 'meta',
    primary: platform === 'win32' ? 'control' : 'meta',
  };
  while (key.includes('+') && key.length > 1) {
    const separator = key.indexOf('+');
    const token = key.slice(0, separator).toLowerCase();
    const modifier = Object.hasOwn(aliases, token) ? aliases[token] : null;
    const rest = key.slice(separator + 1);
    if (!modifier || !rest) throw new RabbitError('invalid_argument', `Unknown key combination: ${value}`);
    result[modifier] = true;
    key = rest;
  }
  return { key, ...result };
}

module.exports = { RabbitError, arity, text, number, integer, keyChord };