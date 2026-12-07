'use strict';

const finalizer = new FinalizationRegistry(cleanup => {
  try { cleanup(); }
  catch (error) { process.emitWarning(`Rabbit power request cleanup failed: ${error.message}`, { code: 'RABBIT_POWER_CLEANUP' }); }
});

class PowerRequest {
  constructor(cleanup) {
    this._cleanup = cleanup;
    finalizer.register(this, cleanup, this);
  }

  release() {
    if (!this._cleanup) return;
    // Retain ownership on failure, allowing an explicit retry.
    this._cleanup();
    this._cleanup = null;
    finalizer.unregister(this);
  }
}

module.exports = { PowerRequest };