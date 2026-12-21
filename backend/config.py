from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"


def load_settings() -> dict[str, Any]:
    settings_path = PROJECT_ROOT / "config" / "settings.yaml"
    with settings_path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    # Retain the settings UI's precedence without exporting .env secrets to child processes.
    overrides = dotenv_values(ENV_PATH, encoding="utf-8-sig") if ENV_PATH.is_file() else {}

    def setting(name: str) -> str | None:
        return overrides.get(name, os.environ.get(name))

    llm = data.setdefault("llm", {})
    agent = data.setdefault("agent", {})
    voice = data.setdefault("voice", {})
    llm["api_key"] = setting("DEEPSEEK_API_KEY") or ""
    for section, key, name in (
        (llm, "base_url", "DEEPSEEK_BASE_URL"),
        (llm, "model", "DEEPSEEK_MODEL"),
        (voice, "tts_engine", "WINGMIND_VOICE_TTS_ENGINE"),
        (voice, "tts_voice", "WINGMIND_VOICE_TTS_VOICE"),
        (voice, "whisper_model", "WINGMIND_WHISPER_MODEL"),
    ):
        if value := setting(name):
            section[key] = value
    for section, key, name in (
        (llm, "demo_mode", "WINGMIND_DEMO_MODE"),
        (agent, "require_human_approval", "WINGMIND_REQUIRE_HUMAN_APPROVAL"),
        (voice, "tts_enabled", "WINGMIND_VOICE_TTS_ENABLED"),
        (voice, "auto_send", "WINGMIND_VOICE_AUTO_SEND"),
    ):
        value = (setting(name) or "").strip().lower()
        if value in {"true", "false", "yes", "no", "1", "0"}:
            section[key] = value in {"1", "true", "yes"}
    retries = setting("WINGMIND_MAX_RETRIES")
    if retries and retries.isdecimal():
        agent["max_retries"] = int(retries)

    return data


def resolve_path(rel_or_abs: str | Path) -> Path:
    p = Path(rel_or_abs)
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


def ensure_workspace() -> None:
    """Prepare the bundled examples without CATIA, cloud calls or overwriting a working copy."""
    paths = load_settings()["paths"]
    workspace = (PROJECT_ROOT / "workspace").resolve()
    source = resolve_path(paths["source_models_dir"])
    working = resolve_path(paths["working_copy_dir"]).resolve()
    catalog = resolve_path(paths["catalog_path"]).resolve()
    if not working.is_relative_to(workspace) or not catalog.is_relative_to(workspace):
        raise ValueError("工作副本和模型目录必须位于 workspace 内。")
    working.mkdir(parents=True, exist_ok=True)
    catalog.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        for src in source.iterdir():
            if not src.is_file() or src.suffix.lower() not in {".catpart", ".catproduct"}:
                continue
            dst = working / src.name
            if dst.exists():
                continue
            try:
                with src.open("rb") as original, dst.open("xb") as copy:
                    shutil.copyfileobj(original, copy)
            except FileExistsError:
                continue  # Another entry point initialized this file.
    if catalog.exists():
        return

    # This is a directory of files, not a live scan. Do not fabricate measurements.
    parts = {}
    for part in sorted(working.glob("*.CATPart")):
        mapping = resolve_path(paths["param_map_dir"]) / f"{part.stem}.yaml"
        doc = yaml.safe_load(mapping.read_text(encoding="utf-8")) if mapping.is_file() else {}
        params = [
            {"short_name": p["catia_name"], "value": p.get("default_value"), "unit": p.get("unit", ""),
             "is_numeric": isinstance(p.get("default_value"), (int, float)), "source": "mapped_default"}
            for p in (doc or {}).get("parameters", []) if p.get("catia_name")
        ]
        parts[part.stem] = {
            "part_name": part.stem, "file_name": part.name, "file_path": str(part),
            "source_group": "example", "parameters": params, "parameter_count": len(params),
            "numeric_parameter_count": sum(p["is_numeric"] for p in params),
            "measure": {k: "待实测" for k in ("volume_cm3", "mass_g", "area_cm2")},
            "features": {}, "preview_url": "",
        }
    if parts:
        initial = {
            "assembly_name": paths["assembly_name"], "assembly_tree": {}, "assembly_preview_url": "",
            "catalog_source": "bundled_examples", "parts": parts, "part_count": len(parts),
        }
        try:
            with catalog.open("x", encoding="utf-8") as output:
                json.dump(initial, output, ensure_ascii=False, indent=2)
        except FileExistsError:
            pass
