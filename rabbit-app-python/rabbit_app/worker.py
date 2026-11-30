import ctypes
import json
import linecache
import os
from pathlib import Path
import socket
import sys
import threading
import weakref

import rabbit


def configure_worker_process():
    if sys.platform != "darwin":
        return
    from rabbit.backends.darwin import bind, library

    library("AppKit")
    objc = library("objc")
    pointer = ctypes.c_void_p
    get_class = bind(objc, "objc_getClass", pointer, [ctypes.c_char_p])
    selector = bind(objc, "sel_registerName", pointer, [ctypes.c_char_p])
    message = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", objc))
    set_policy = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer, ctypes.c_long)(("objc_msgSend", objc))
    pool_push = bind(objc, "objc_autoreleasePoolPush", pointer, [])
    pool_pop = bind(objc, "objc_autoreleasePoolPop", None, [pointer])
    pool = pool_push()
    try:
        application = message(get_class(b"NSApplication"), selector(b"sharedApplication"))
        if not application or not set_policy(application, selector(b"setActivationPolicy:"), 2):
            print("Rabbit worker: macOS could not disable Dock activation.", file=sys.stderr)
    finally:
        pool_pop(pool)


def main():
    configure_worker_process()
    connection = socket.create_connection(("127.0.0.1", int(os.environ["RABBIT_CONTROL_PORT"])), timeout=10)
    connection.settimeout(None)
    stream = connection.makefile("rwb")
    stream.write((os.environ.pop("RABBIT_CONTROL_TOKEN") + "\n").encode())
    stream.flush()
    request = json.loads(stream.readline())
    lock = threading.Lock()
    context_lock = threading.Lock()
    contexts = weakref.WeakSet([rabbit._default])
    control_state = "running"
    original_init = rabbit.Rabbit.__init__

    def register_context(instance, *arguments, **keywords):
        original_init(instance, *arguments, **keywords)
        with context_lock:
            contexts.add(instance)
            if control_state == "paused":
                instance.pause()
            elif control_state == "cancelled":
                instance.cancel()

    rabbit.Rabbit.__init__ = register_context

    def send(state):
        with lock:
            try:
                stream.write((json.dumps({"state": state}) + "\n").encode())
                stream.flush()
            except OSError:
                pass

    def controls():
        nonlocal control_state
        try:
            for line in stream:
                command = json.loads(line).get("command")
                if command not in ("pause", "resume", "cancel"):
                    continue
                with context_lock:
                    control_state = {"pause": "paused", "resume": "running", "cancel": "cancelled"}[command]
                    for context in tuple(contexts):
                        getattr(context, command)()
                if command != "cancel":
                    send(control_state)
        except (OSError, ValueError):
            pass

    threading.Thread(target=controls, daemon=True).start()
    path = request["path"]
    source = request["source"]
    sys.path.insert(0, str(Path(path).parent))
    sys.argv = [path]
    linecache.cache[path] = (len(source), None, source.splitlines(keepends=True), path)
    send("running")
    try:
        exec(compile(source, path, "exec"), {"__name__": "__main__", "__file__": path, "__package__": None})
    except rabbit.RabbitError as error:
        if error.code != "cancelled":
            raise
    finally:
        try:
            connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        connection.close()


if __name__ == "__main__":
    main()