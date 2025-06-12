# SPDX-License-Identifier: AGPL-3.0-or-later

import asyncio


def main():
    from . import run

    try:
        asyncio.run(run())
    except (KeyboardInterrupt, RuntimeError):
        print("Goodbye...")
    pass


if __name__ == "__main__":
    main()
