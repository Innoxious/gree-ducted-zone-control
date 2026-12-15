"""Read-only live smoke test for the staged Gree ducted client."""

from __future__ import annotations

import asyncio
import sys

from custom_components.gree.const import MASTER_STATUS_COLUMNS, ZONE_STATUS_COLUMNS
from custom_components.gree.protocol import GreeDuctedClient


async def main() -> None:
    host = sys.stdin.readline().strip()
    mac = sys.stdin.readline().strip()
    client = GreeDuctedClient(host, 7000, mac, timeout=3)
    master = await client.async_get_status(0, MASTER_STATUS_COLUMNS)
    await asyncio.sleep(0.25)
    zone = await client.async_get_status(2, ZONE_STATUS_COLUMNS)
    print(
        {
            "zone_0": {"Pow": master["Pow"], "Mod": master["Mod"]},
            "zone_2": {"Pow": zone["Pow"], "StTem": zone["StTem"]},
            "field_count": len(master),
        }
    )


if __name__ == "__main__":
    asyncio.run(main())
