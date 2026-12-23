from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml
from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"


def resolve_path(path: str | Path) -> Path:
    return (PROJECT_ROOT / path).resolve()


def load_settings() -> dict:
    data = yaml.safe_load(resolve_path("config/settings.yaml").read_text(encoding="utf-8-sig"))
    overrides = dotenv_values(ENV_PATH, encoding="utf-8-sig") if ENV_PATH.is_file() else {}

    def setting(key: str) -> str:
        return (overrides.get(key, os.environ.get(key)) or "").strip()

    data["llm"]["api_key"] = setting("DEEPSEEK_API_KEY")
    for section, key, name in (
        ("app", "theme", "CATIAGENT_THEME"),
        ("llm", "base_url", "DEEPSEEK_BASE_URL"),
        ("llm", "model", "DEEPSEEK_MODEL"),
        ("llm", "demo_mode", "CATIAGENT_DEMO_MODE"),
        ("voice", "tts_engine", "CATIAGENT_VOICE_TTS_ENGINE"),
        ("voice", "tts_voice", "CATIAGENT_VOICE_TTS_VOICE"),
        ("voice", "whisper_model", "CATIAGENT_WHISPER_MODEL"),
        ("voice", "tts_enabled", "CATIAGENT_VOICE_TTS_ENABLED"),
        ("voice", "auto_send", "CATIAGENT_VOICE_AUTO_SEND"),
    ):
        value = setting(name)
        if isinstance(data[section][key], bool):
            if value.lower() in {"true", "false", "yes", "no", "1", "0"}:
                data[section][key] = value.lower() in {"true", "yes", "1"}
        elif value:
            data[section][key] = value
    local = resolve_path("workspace/mcp-python.txt")
    python = setting("CATIAGENT_MCP_PYTHON")
    if not python and local.is_file():
        python = local.read_text(encoding="utf-8-sig").strip()
    data["mcp_python"] = python or sys.executable
    return data


def folder(key: str) -> Path:
    return resolve_path(load_settings()["paths"][key + "_dir"])


def ensure_workspace() -> None:
    for directory in load_settings()["paths"].values():
        resolve_path(directory).mkdir(exist_ok=True, parents=True)
