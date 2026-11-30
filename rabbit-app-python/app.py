from pathlib import Path
import sys

bot_project = Path(__file__).resolve().parent.parent / "rabbit-bot-python"
if bot_project.is_dir():
    sys.path.insert(0, str(bot_project))

from rabbit_app.__main__ import main


if __name__ == "__main__":
    main()