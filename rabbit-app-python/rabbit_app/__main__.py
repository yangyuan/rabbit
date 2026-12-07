import asyncio


async def run():
    from flut import run_app_async

    from .controller import AppController
    from .hotkeys import Hotkeys
    from .inspection import Inspection
    from .ui.app import RabbitApp

    controller = AppController()
    hotkeys = Hotkeys(lambda action: None)
    inspection = Inspection()
    close_task = None
    app_task = None
    exit_requested = False

    async def close():
        try:
            controller.save_all()
        finally:
            inspection.close()
            try:
                await hotkeys.close()
            finally:
                await controller.close()

    async def close_requested():
        nonlocal close_task
        if close_task is None:
            # Flut awaits on_close before engine teardown. Stop callbacks first:
            # saving and stopping services can both notify the UI again.
            controller.begin_close()
            close_task = asyncio.create_task(close())
        await asyncio.shield(close_task)

    async def exit_app():
        nonlocal exit_requested
        try:
            await close_requested()
        finally:
            exit_requested = True
            if app_task is not None:
                # Let run_app_async's finally shut down Flut; do not terminate
                # the process before Python/native cleanup can run.
                app_task.cancel()

    try:
        app_task = asyncio.create_task(run_app_async(
            RabbitApp(controller, hotkeys, inspection, exit_app),
            title="Rabbit", width=1100, height=760, app_id="com.yangyuan.rabbit",
            on_close=close_requested,
        ))
        await app_task
    except asyncio.CancelledError:
        if not exit_requested:
            raise
    finally:
        await close_requested()


def main():
    asyncio.run(run())


if __name__ == "__main__":
    main()