import asyncio
from collections import deque
import ctypes
from functools import lru_cache
import io
import logging
import math
import struct
import sys
import time
import wave


TONES = {"start": (400, 700), "stop": (700, 400)}
TONE_MILLISECONDS = 125


@lru_cache(maxsize=2)
def tone_wave(frequencies):
    """The legacy ascending/descending cue as in-memory mono PCM audio."""
    rate = 24000
    samples = rate * TONE_MILLISECONDS // 1000
    ramp = rate // 200
    frames = bytearray()
    for frequency in frequencies:
        for index in range(samples):
            envelope = min(1.0, index / ramp, (samples - 1 - index) / ramp)
            value = round(6000 * envelope * math.sin(2 * math.pi * frequency * index / rate))
            frames.extend(struct.pack("<h", value))
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(frames)
    return output.getvalue()


class MacSoundPlayer:
    def __init__(self):
        self.appkit = ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        self.objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")

        def bind(name, result, arguments):
            function = getattr(self.objc, name)
            function.restype, function.argtypes = result, arguments
            return function

        pointer = ctypes.c_void_p
        self.get_class = bind("objc_getClass", pointer, [ctypes.c_char_p])
        self.selector = bind("sel_registerName", pointer, [ctypes.c_char_p])
        self.message = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", self.objc))
        self.data = ctypes.CFUNCTYPE(pointer, pointer, pointer, pointer, ctypes.c_size_t)(("objc_msgSend", self.objc))
        self.init_sound = ctypes.CFUNCTYPE(pointer, pointer, pointer, pointer)(("objc_msgSend", self.objc))
        self.boolean = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer)(("objc_msgSend", self.objc))
        self.release = ctypes.CFUNCTYPE(None, pointer, pointer)(("objc_msgSend", self.objc))
        self.pool_push = bind("objc_autoreleasePoolPush", pointer, [])
        self.pool_pop = bind("objc_autoreleasePoolPop", None, [pointer])

    def play(self, frequencies):
        audio = tone_wave(frequencies)
        buffer = ctypes.create_string_buffer(audio)
        sound = None
        pool = self.pool_push()
        try:
            data = self.data(self.get_class(b"NSData"), self.selector(b"dataWithBytes:length:"), buffer, len(audio))
            if not data:
                raise RuntimeError("Cannot allocate macOS sound data")
            allocated = self.message(self.get_class(b"NSSound"), self.selector(b"alloc"))
            sound = self.init_sound(allocated, self.selector(b"initWithData:"), data)
            if not sound or not self.boolean(sound, self.selector(b"play")):
                raise RuntimeError("macOS could not play the notification sound")
            deadline = time.monotonic() + 2
            while self.boolean(sound, self.selector(b"isPlaying")):
                if time.monotonic() >= deadline:
                    raise RuntimeError("macOS notification playback did not finish")
                time.sleep(0.01)
        finally:
            if sound:
                self.boolean(sound, self.selector(b"stop"))
                self.release(sound, self.selector(b"release"))
            self.pool_pop(pool)


class ActionSounds:
    """Short app-only cues; serialized off the UI loop and drained on close."""

    def __init__(self):
        self._queue = deque(maxlen=8)
        self._task = None
        self._closed = False
        self._mac = None
        self._warned = False

    def play(self, action):
        if self._closed or sys.platform not in ("win32", "darwin"):
            return
        self._queue.append(TONES[action])
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain())

    def _play(self, frequencies):
        if sys.platform == "win32":
            import winsound

            for frequency in frequencies:
                winsound.Beep(frequency, TONE_MILLISECONDS)
        elif sys.platform == "darwin":
            if self._mac is None:
                self._mac = MacSoundPlayer()
            self._mac.play(frequencies)

    async def _drain(self):
        while self._queue and not self._closed:
            frequencies = self._queue.popleft()
            try:
                await asyncio.to_thread(self._play, frequencies)
            except Exception as error:
                if not self._warned:
                    self._warned = True
                    try:
                        logging.getLogger(__name__).warning("Notification sound unavailable: %s", error)
                    except Exception:
                        pass

    async def close(self):
        self._closed = True
        self._queue.clear()
        if self._task is not None:
            await asyncio.shield(self._task)