import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rabbit


async def main() -> None:
    print("Focus a blank text document on the primary display within five seconds.", flush=True)
    await rabbit.sleep(5000)

    await rabbit.input("Hello Rabbit!")
    await rabbit.press("Enter")
    await rabbit.input("This text was typed by Python.")

    print("Open windows:")
    for listed_window in await rabbit.window_list():
        print(f'{listed_window["id"]}: {listed_window["title"]} (PID {listed_window["pid"]}, bundle {listed_window["bundle_id"] or "-"})')
        await rabbit.window_release(listed_window["id"])

    window = await rabbit.window_focused()
    if not window:
        print("No focused window found.")
        return

    try:
        bounds = await rabbit.window_rect(window)
        if bounds is None:
            print("Window geometry is unavailable; skipping mouse actions.")
            return
        left, top, width, height = bounds
        await rabbit.moveto(left + width / 2, top + height / 2)
        await rabbit.doubleclick()
        await rabbit.input("Mouse and keyboard automation.")
    finally:
        await rabbit.window_release(window)


if __name__ == "__main__":
    asyncio.run(main())