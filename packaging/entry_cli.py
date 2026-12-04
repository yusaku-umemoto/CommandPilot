"""配る形の CLI の入口（PyInstaller が ``commandpilot-cli`` / ``commandpilot-cli.exe`` にする。REQ-68）。

開発では ``commandpilot-cli``（``commandpilot.cli.main:main``）と同じ。
"""

import multiprocessing
import sys

from commandpilot.cli.main import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
