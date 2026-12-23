"""Opt-in checks use the installed server, never a bundled implementation."""
import asyncio
import os

import pytest

from backend.agents.planner import offline, prepare
from backend.catia_mcp.client import CatiaMCPClient


@pytest.mark.skipif(os.getenv("CATIAGENT_MCP_E2E") != "1", reason="Needs an external MCP installation")
def test_external_stdio_and_real_schemas():
    async def check():
        client = CatiaMCPClient()
        try:
            tools = await client.list_tool_definitions()
            assert all(t["name"].startswith("catia_") for t in tools)
            assert {"catia_connect", "catia_pad", "catia_export"} <= set(await client.list_tools())
            for request in [
                "创建一个直径 50 mm、高 20 mm 的圆柱，然后导出 STEP",
                "创建一个 60x30x10 的长方体",
                "创建法兰盘，外径120，中心孔40，分度圆85，均布6个直径10的螺栓孔",
                "测量体积，切换到俯视图，然后截图",
                "生成三视图工程图并导出 PDF",
                "创建变截面管道曲面，入口半径60，出口半径40，长度200，加厚2.5毫米",
                "查看参数", "查看装配树和装配约束",
            ]:
                assert prepare(offline(request), tools)["steps"]
        finally:
            await client.stop()
        assert not client.is_started
    asyncio.run(check())


@pytest.mark.skipif(os.getenv("CATIAGENT_CATIA_E2E") != "1", reason="Needs a running CATIA V5 session")
def test_connection_and_documents():
    async def check():
        client = CatiaMCPClient()
        try:
            assert (await client.call_tool("catia_connect"))["ok"]
            assert (await client.call_tool("catia_list_documents"))["ok"]
        finally:
            await client.stop()
    asyncio.run(check())
