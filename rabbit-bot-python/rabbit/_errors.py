from functools import wraps
import logging
import threading
import time

from ._contracts import RabbitError


_OPERATIONAL_CODES = {"platform_error", "permission_denied", "unsupported", "stale_window", "timeout"}


def operational_error(error):
    if isinstance(error, RabbitError):
        return error if error.code in _OPERATIONAL_CODES else None
    if isinstance(error, OSError):
        return RabbitError("platform_error", str(error))
    return None


class WarningLog:
    def __init__(self):
        self._times = {}
        self._lock = threading.Lock()
        self._clock = time.monotonic

    def warn(self, operation, error):
        # Bound the cache by operation/category, not changing native messages.
        key = operation, error.code
        now = self._clock()
        with self._lock:
            previous = self._times.get(key)
            if previous is not None and now - previous < 5:
                return
            self._times[key] = now
        try:
            logging.getLogger("rabbit").warning("%s failed: %s", operation, error)
        except Exception:
            # A broken output stream/handler must not turn a warning into a crash.
            pass


def recover(default=lambda: None):
    """Recover only at the public boundary, after internal cleanup/unwinding."""
    def decorate(method):
        @wraps(method)
        async def wrapped(self, *args, **kwargs):
            try:
                return await method(self, *args, **kwargs)
            except Exception as error:
                failure = operational_error(error)
                if failure is None:
                    raise
                if self._cancelled:
                    await self._checkpoint()
                self._warnings.warn(method.__name__, failure)
                return default()
        return wrapped
    return decorate


def recover_sync(default=lambda: None):
    def decorate(method):
        @wraps(method)
        def wrapped(self, *args, **kwargs):
            try:
                return method(self, *args, **kwargs)
            except Exception as error:
                failure = operational_error(error)
                if failure is None:
                    raise
                self._warnings.warn(method.__name__, failure)
                return default()
        return wrapped
    return decorate