import asyncio
import codecs
from collections import deque
import json
import os
from pathlib import Path
import secrets
import signal
import sys


def python_command(settings: dict) -> list[str]:
    executable = os.path.expanduser(settings.get("python") or sys.executable)
    return [executable, "-u", str(Path(__file__).with_name("worker.py"))]


class ScriptRunner:
    def __init__(self, on_change=lambda: None):
        self.on_change = on_change
        self.state = "idle"
        self.script = None
        self.output = deque(maxlen=2000)
        self._output_size = 0
        self.process = None
        self._server = None
        self._control = None
        self._task = None
        self._stop_requested = False
        self._job = None
        self._closed = False

    @property
    def active(self):
        return self.state in ("starting", "running", "paused", "stopping")

    def _changed(self):
        self.on_change()

    def _log(self, text, stream="stdout"):
        if len(self.output) == self.output.maxlen:
            self._output_size -= len(self.output[0][1])
        self.output.append((stream, text))
        self._output_size += len(text)
        while self._output_size > 65536 and self.output:
            self._output_size -= len(self.output.popleft()[1])
        self._changed()

    def clear_output(self):
        self.output.clear()
        self._output_size = 0
        self._changed()

    async def start(self, path: Path, source: str, settings: dict):
        if self.active:
            return
        if self._closed:
            raise RuntimeError("The script runner is closed")
        if path.suffix != ".py":
            raise ValueError("The app runs Python scripts only")
        self.state = "starting"
        self.script = path.name
        self.clear_output()
        self._stop_requested = False
        self._changed()
        token = secrets.token_hex(24)
        connected = asyncio.Event()
        prepared = asyncio.Event()
        root = Path(__file__).resolve().parents[2]
        payload = {"path": str(path), "source": source}

        async def control(reader, writer):
            try:
                greeting = await asyncio.wait_for(reader.readline(), 5)
                if greeting.decode().strip() != token or self._control is not None:
                    return
                self._control = writer
                await prepared.wait()
                if self._stop_requested or self._closed:
                    return
                writer.write((json.dumps(payload) + "\n").encode())
                await writer.drain()
                connected.set()
                while line := await reader.readline():
                    message = json.loads(line)
                    if message.get("state") in ("running", "paused") and not self._stop_requested:
                        self.state = message["state"]
                        self._changed()
            except (ConnectionError, asyncio.TimeoutError, ValueError, UnicodeError):
                pass
            finally:
                if self._control is writer:
                    self._control = None
                writer.close()

        try:
            self._server = await asyncio.start_server(control, "127.0.0.1", 0, limit=4 * 1024 * 1024)
            if self._closed or self._stop_requested:
                await self._close_server()
                self.state = "stopped"
                self._changed()
                return
            port = self._server.sockets[0].getsockname()[1]
            environment = os.environ.copy()
            environment.update(RABBIT_CONTROL_PORT=str(port), RABBIT_CONTROL_TOKEN=token)
            environment["PYTHONUNBUFFERED"] = "1"
            source_bot = root / "rabbit-bot-python"
            if source_bot.is_dir():
                environment["PYTHONPATH"] = str(source_bot) + os.pathsep + environment.get("PYTHONPATH", "")
            command = python_command(settings)
            options = {"start_new_session": True} if os.name != "nt" else {}
            self.process = await asyncio.create_subprocess_exec(
                *command, cwd=path.parent, env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options,
            )
            if os.name == "nt":
                self._job = WindowsJob(self.process.pid)
            self._task = asyncio.create_task(self._watch(self.process))
            prepared.set()
            if self._closed or self._stop_requested:
                await self.stop()
                return
            try:
                await asyncio.wait_for(connected.wait(), 10)
            except asyncio.TimeoutError:
                if self.process and self.process.returncode is None:
                    await self.stop()
                raise RuntimeError("The script runtime did not initialize. Check the output and runtime settings.")
        except Exception as error:
            self._stop_requested = True
            prepared.set()
            self._log(str(error), "stderr")
            if self.process and self.process.returncode is None:
                await self.stop()
            self.state = "failed"
            await self._close_server()
            self._changed()
            raise

    async def _read_output(self, stream, name):
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while data := await stream.read(4096):
            self._log(decoder.decode(data), name)
        remaining = decoder.decode(b"", final=True)
        if remaining:
            self._log(remaining, name)

    async def _watch(self, process):
        readers = [asyncio.create_task(self._read_output(process.stdout, "stdout")),
                   asyncio.create_task(self._read_output(process.stderr, "stderr"))]
        await process.wait()
        self._terminate_tree(process)
        try:
            await asyncio.wait_for(asyncio.gather(*readers), 1)
        except asyncio.TimeoutError:
            pass
        self.state = "stopped" if self._stop_requested else "completed" if process.returncode == 0 else "failed"
        self.process = None
        await self._close_server()
        self._changed()

    def _terminate_tree(self, process):
        if self._job:
            self._job.close()
            self._job = None
        elif os.name != "nt":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif process.returncode is None:
            process.kill()

    async def _close_server(self):
        if self._control:
            self._control.close()
            self._control = None
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _send(self, command):
        if self._control:
            self._control.write((json.dumps({"command": command}) + "\n").encode())
            try:
                await self._control.drain()
            except ConnectionError:
                pass

    async def pause(self):
        if self.state == "running":
            await self._send("pause")

    async def resume(self):
        if self.state == "paused":
            await self._send("resume")

    async def stop(self):
        process = self.process
        self._stop_requested = True
        if not process:
            if self.state == "starting":
                self.state = "stopping"
                self._changed()
            return
        self.state = "stopping"
        self._changed()
        await self._send("cancel")
        try:
            await asyncio.wait_for(asyncio.shield(process.wait()), 1.5)
        except asyncio.TimeoutError:
            self._terminate_tree(process)
            await process.wait()
        if self._task:
            await self._task

    async def close(self):
        self._closed = True
        await self.stop()
        await self._close_server()


class WindowsJob:
    def __init__(self, process_id):
        import ctypes
        from ctypes import wintypes

        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.kernel.SetInformationJobObject.restype = wintypes.BOOL
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.handle = self.kernel.CreateJobObjectW(None, None)
        limits = ctypes.create_string_buffer(144)
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000
        process = self.kernel.OpenProcess(0x0100 | 0x0001, False, process_id)
        try:
            if not self.handle or not process or not self.kernel.SetInformationJobObject(self.handle, 9, limits, len(limits)) or not self.kernel.AssignProcessToJobObject(self.handle, process):
                raise OSError("Cannot isolate the script process in a Windows job")
        except Exception:
            self.close()
            raise
        finally:
            if process:
                self.kernel.CloseHandle(process)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None