import weakref


class PowerRequest:
    """An owned, explicitly releasable native power request."""

    def __init__(self, cleanup):
        self._cleanup = cleanup
        self._finalizer = weakref.finalize(self, cleanup)

    def release(self):
        if self._finalizer.alive:
            # Retain ownership if cleanup fails so an explicit retry is possible.
            self._cleanup()
            self._finalizer.detach()