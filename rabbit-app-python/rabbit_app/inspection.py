import asyncio

from rabbit import Rabbit, RabbitError


class Inspection:
    def __init__(self):
        self.windows_bot = Rabbit()
        self.cursor_bot = Rabbit()
        self._watchers = set()

    async def windows(self) -> list[dict]:
        windows = await self.windows_bot.window_list()
        try:
            return [{"title": item["title"], "pid": item["pid"], "bundle_id": item.get("bundle_id"),
                     "selector": self.selector(item)} for item in windows]
        finally:
            for item in windows:
                await self.windows_bot.window_release(item["id"])

    @staticmethod
    def selector(window: dict) -> str:
        title = window.get("title") or ""
        bundle = window.get("bundle_id")
        if bundle:
            return f"await rabbit.window_find({title!r}, bundle_id={bundle!r})"
        return f"await rabbit.window_find({title!r})" if title else ""

    async def cursor(self, mode="normalized") -> dict:
        self.cursor_bot.coordinate_mode(mode)
        x, y = await self.cursor_bot.position()
        identifier = None
        cursor_hash = None
        if self.cursor_bot.capability("cursor_id"):
            try:
                identifier = await self.cursor_bot.mouse_get_cursor_id()
            except RabbitError as error:
                if error.code != "unsupported":
                    raise
        if self.cursor_bot.capability("cursor_hash"):
            try:
                cursor_hash = await self.cursor_bot.mouse_get_cursor_hash()
            except RabbitError as error:
                if error.code != "unsupported":
                    raise
        return {"x": x, "y": y, "cursor_id": identifier, "cursor_hash": cursor_hash, "mode": mode,
            "statement": f"rabbit.coordinate_mode({mode!r})\nawait rabbit.moveto({x:g}, {y:g})"}

    async def watch_cursor(self, callback, stopped: asyncio.Event, mode):
        self._watchers.add(stopped)
        try:
            while not stopped.is_set():
                try:
                    result = await self.cursor(mode())
                    if not stopped.is_set():
                        callback(result, "")
                except Exception as error:
                    if not stopped.is_set():
                        callback(None, str(error))
                try:
                    await asyncio.wait_for(stopped.wait(), 0.1)
                except asyncio.TimeoutError:
                    pass
        finally:
            self._watchers.discard(stopped)

    def close(self):
        for stopped in tuple(self._watchers):
            stopped.set()