import asyncio
import os


async def run():
    from flut import run_app_async

    from .controller import AppController
    from .hotkeys import Hotkeys
    from .inspection import Inspection
    from .ui.app import RabbitApp

    controller = AppController()
    hotkeys = Hotkeys(lambda action: None)
    inspection = Inspection()
    closed = False

    async def cleanup():
        nonlocal closed
        if closed:
            return
        closed = True
        inspection.close()
        try:
            await hotkeys.close()
        finally:
            await controller.close()

    async def close_requested():
        controller.save_all()
        await cleanup()

    async def exit_app():
        await cleanup()
        asyncio.get_running_loop().call_soon(lambda: os._exit(0))

    try:
        await run_app_async(
            RabbitApp(controller, hotkeys, inspection, exit_app),
            title="Rabbit", width=1100, height=760, app_id="com.yangyuan.rabbit",
            on_close=close_requested,
        )
    finally:
        await cleanup()


def main():
    asyncio.run(run())


if __name__ == "__main__":
    main()