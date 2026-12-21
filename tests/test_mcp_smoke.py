from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.catia_mcp.client import CatiaMCPClient  # noqa: E402


def test_mcp_stdio_smoke() -> None:
    async def _run() -> None:
        client = CatiaMCPClient()
        try:
            tools = await client.list_tools()
            assert "get_status" in tools
            assert "set_parameters" in tools
            assert "list_parameters" in tools
            assert "rollback_version" in tools

            st = await client.call_tool("connect_catia", {"ensure_visible": True})
            assert st.get("connected") is True

            # Verify repeated status/connect calls across worker threads never hit CoInitialize errors
            for _ in range(5):
                s = await client.call_tool("get_status", {})
                assert s.get("connected") is True, f"get_status failed: {s}"
                c = await client.call_tool("connect_catia", {"ensure_visible": True})
                assert c.get("connected") is True, f"connect_catia failed: {c}"

            parts = await client.call_tool("list_parts", {})
            assert parts.get("ok") is True
            assert len(parts.get("parts", [])) >= 22

            meas = await client.call_tool("measure_part", {"part_name": "gear_rib"})
            assert meas.get("ok") is True
            assert meas["measure"]["volume_cm3"] > 100.0
        finally:
            await client.stop()

    asyncio.run(_run())
