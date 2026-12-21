"""Regression checks for the bundled server. No live CATIA instance or keys needed."""

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from jsonschema import Draft202012Validator

import catia_mcp
from catia_mcp.policy import READ_ONLY_TOOLS
from catia_mcp.server import CATIAMCPServer
from backend.catia_mcp.client import CatiaMCPClient
from backend.catia_mcp.registry import WingMindTools
from backend.catia_mcp.server import WingMindServer
from backend.config import PROJECT_ROOT


def test_native_runtime_with_wingmind_extensions():
    assert Path(catia_mcp.__file__).resolve().parent == PROJECT_ROOT / "catia_mcp"
    assert (PROJECT_ROOT / "catia_mcp/LICENSE").is_file()
    server = WingMindServer()
    try:
        assert isinstance(server, CATIAMCPServer)
        assert server.manager.connection is server.part_design_tools.conn is server.connection
        definitions = server.list_tools()
        names = {d.name for d in definitions}
        assert len(names) == len(definitions) == 130
        assert len([n for n in names if n.startswith("catia_")]) == 111
        assert {
            "catia_kin_drive_mechanism", "catia_boolean_remove", "catia_gsd_sweep",
            "catia_drawing_add_view", "catia_set_formula", "catia_groove", "catia_export",
            "create_solid_part", "create_solid_assembly", "create_gsd_surface_part",
            "rollback_version", "set_parameters", "measure_part",
        } <= names
        for schema in server._schemas.values():
            Draft202012Validator.check_schema(schema)
        schema = server._schemas["create_solid_part"]
        example = PROJECT_ROOT / "examples/double_groove_pulley.build.json"
        Draft202012Validator(schema).validate({"spec": json.loads(example.read_text(encoding="utf-8"))})
        assert "groove" in schema["$defs"]["SolidStep"]["properties"]["op"]["enum"]
    finally:
        asyncio.run(server.close())


def test_single_worker_and_alert_restoration(monkeypatch):
    async def run():
        s = WingMindServer()
        ids = []
        app = SimpleNamespace(Caption="test", DisplayFileAlerts=True)
        monkeypatch.setattr(s.connection, "app", app)

        def native(name, arguments):
            ids.append(threading.get_ident())
            assert app.DisplayFileAlerts is True
            return "native"

        def workspace(name, arguments):
            ids.append(threading.get_ident())
            assert app.DisplayFileAlerts is False
            raise ValueError("synthetic build failure")

        monkeypatch.setattr(s.document_tools, "execute", native)
        monkeypatch.setattr(s.wingmind, "execute", workspace)
        try:
            before, error, after = await asyncio.gather(
                s.call_tool("catia_list_documents", {}),
                s.call_tool("measure_part", {"part_name": "test"}),
                s.call_tool("catia_list_documents", {}),
            )
            assert before.content[0].text == after.content[0].text == "native"
            assert error.model_dump(by_alias=True)["isError"]
            assert len(ids) == 3 and len(set(ids)) == 1 and ids[0] != threading.get_ident()
            assert app.DisplayFileAlerts is True
        finally:
            await s.close()

    asyncio.run(run())


def test_external_document_is_not_mutated(monkeypatch, tmp_path):
    async def run():
        s = WingMindServer()
        active = SimpleNamespace(Name="part.CATPart", FullName=str(tmp_path / "part.CATPart"))
        monkeypatch.setattr(s.connection, "app", SimpleNamespace(Caption="test", ActiveDocument=active))
        pad = Mock(return_value="pad")
        monkeypatch.setattr(s.part_design_tools, "execute", pad)
        try:
            for target in (str(tmp_path / active.Name), active.Name, str(s.manager.versions_dir / active.Name)):
                active.FullName = target
                result = await s.call_tool("catia_pad", {"height": 3})
                assert json.loads(result.content[0].text)["code"] == "WORKSPACE_PROTECTED"
            pad.assert_not_called()
            active.FullName = str(s.manager.generated_dir / active.Name)
            result = await s.call_tool("catia_pad", {"height": 3})
            assert result.content[0].text == "pad"
            pad.assert_called_once()
        finally:
            await s.close()
    asyncio.run(run())


@pytest.mark.parametrize("read_only", [True, False])
def test_real_stdio_without_catia(monkeypatch, tmp_path, read_only):
    monkeypatch.setenv("CATIA_MCP_READ_ONLY", "1" if read_only else "0")
    monkeypatch.chdir(tmp_path)

    async def run():
        client = CatiaMCPClient()
        client.log_file = tmp_path / "test.jsonl"
        try:
            await asyncio.create_task(client.start())
            names = set(await client.list_tools())
            if read_only:
                assert names == READ_ONLY_TOOLS | WingMindTools.read_only
            else:
                assert len(names) == 130
            assert (await client.call_tool("list_parts"))["ok"]
            for name in ("catia_pad", "create_solid_part", "set_parameters"):
                failed = await client.call_tool(name, {})
                assert not failed["ok"] and failed["error"]
                assert failed["code"] == ("READ_ONLY_MODE" if read_only else "INVALID_ARGUMENT")
                assert failed["effects"]["modified"] is False
            if not read_only:
                escape = await client.call_tool("catia_export", {"file_path": "workspace/../out.stp"})
                assert escape["code"] == "WORKSPACE_PROTECTED"
                assert not (PROJECT_ROOT / "out.stp").exists()
        finally:
            await asyncio.create_task(client.stop())
        assert not client.is_started

    asyncio.run(run())


@pytest.mark.parametrize("tool", ["create_solid_part", "catia_groove", "catia_save_document"])
def test_disconnected_write_never_replayed(tool, tmp_path):
    client = CatiaMCPClient()
    client.log_file = tmp_path / "test.jsonl"
    client._session = SimpleNamespace(call_tool=AsyncMock(side_effect=OSError("lost response")))
    result = asyncio.run(client.call_tool(tool, {}))
    assert not result["ok"] and result["retryable"] is False
    assert result["code"] == "TRANSPORT_ERROR"
    client._session.call_tool.assert_awaited_once()
