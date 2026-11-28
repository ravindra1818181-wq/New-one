"""Launcher used by Replit's default Python workflow."""

import asyncio

from app.main import main


if __name__ == "__main__":
    asyncio.run(main())
