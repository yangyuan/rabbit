'use strict';

const { performance } = require('node:perf_hooks');
const { RabbitError } = require('./contracts');

const operationalCodes = new Set(['platform_error', 'permission_denied', 'unsupported', 'stale_window', 'timeout']);

function operationalError(error) {
  if (error instanceof RabbitError) return operationalCodes.has(error.code) ? error : null;
  // Node system/FFI failures are operational; ordinary programming errors are not.
  if (error instanceof Error && (typeof error.errno === 'number'
      || ['ERR_DLOPEN_FAILED', 'ERR_FFI_CALL_FAILED'].includes(error.code))) {
    return new RabbitError('platform_error', error.message);
  }
  return null;
}

class WarningLog {
  constructor() { this._times = new Map(); this._clock = () => performance.now(); }

  warn(operation, error) {
    const key = `${operation}:${error.code}`, now = this._clock();
    const previous = this._times.get(key);
    if (previous !== undefined && now - previous < 5000) return;
    this._times.set(key, now);
    try { console.warn(`[Rabbit] ${operation} failed: ${error.message}`); }
    catch { /* Warning output must not turn an operational failure into a crash. */ }
  }
}

function recover(method, name, fallback) {
  return async function (...args) {
    try { return await method.apply(this, args); }
    catch (error) {
      const failure = operationalError(error);
      if (!failure) throw error;
      if (this._cancelled) await this._checkpoint();
      this._warnings.warn(name, failure);
      return fallback();
    }
  };
}

function recoverSync(method, name, fallback) {
  return function (...args) {
    try { return method.apply(this, args); }
    catch (error) {
      const failure = operationalError(error);
      if (!failure) throw error;
      this._warnings.warn(name, failure);
      return fallback();
    }
  };
}

module.exports = { operationalError, WarningLog, recover, recoverSync };