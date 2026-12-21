from __future__ import annotations

import asyncio
import re
import time
import uuid
from pathlib import Path
from typing import Any

from backend.config import load_settings, resolve_path


def _clean_markdown_for_speech(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    # Remove CATIA internal tree paths inside backticks like `零件几何体\...`
    s = re.sub(r"`[^`]*\\[^`]*`", "", s)
    s = re.sub(r"[`*_#>•|✅❌⚠️🛠️🤖📚🧑‍✈️🗃️👤✈️🎙️🔊]+", " ", s)
    s = re.sub(r"\[[^\]]+\]", " ", s)
    s = s.replace("cm³", "立方厘米").replace("cm²", "平方厘米")
    s = re.sub(r"\bmm\b", "毫米", s, flags=re.IGNORECASE)
    s = re.sub(r"\bg\b", "克", s)
    s = s.replace("Δ", "变化量")
    s = s.replace("→", "调整为")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def format_for_speech(text_or_state: str | dict[str, Any]) -> str:
    """Convert a WingMind run state or markdown string into concise natural Chinese speech."""
    if isinstance(text_or_state, str):
        cleaned = _clean_markdown_for_speech(text_or_state)
        return cleaned[:180]

    state = text_or_state or {}
    intent = str(state.get("intent", ""))
    exec_res = state.get("exec_result") or {}
    reviews = state.get("reviews") or {}
    proc_rev = reviews.get("process") or {}

    if proc_rev and not proc_rev.get("passed", True):
        issues = proc_rev.get("issues") or []
        if issues:
            iss = issues[0]
            msg = _clean_markdown_for_speech(str(iss.get("message", "")))
            sugg = iss.get("suggestion")
            if sugg is not None:
                return f"工艺审查已拦截本次修改。{msg[:80]}，建议调整为 {sugg}。"
            return f"工艺审查未通过。{msg[:100]}"
        return "工艺审查未通过，已拦截执行。"

    if intent == "modify" and exec_res.get("ok"):
        part = state.get("target", {}).get("part") or exec_res.get("part_name") or "目标零件"
        vid = exec_res.get("version_id") or ""
        changes = exec_res.get("semantic_changes") or {}
        ch_parts = []
        for ch in list(changes.values())[:2]:
            dname = ch.get("display_name", "")
            after = ch.get("after")
            unit = _clean_markdown_for_speech(str(ch.get("unit", "")))
            ch_parts.append(f"{dname}已更新为 {after} {unit}".strip())
        ch_txt = "，".join(ch_parts)
        delta_g = exec_res.get("mass_delta_g")
        delta_txt = f"，质量变化 {delta_g} 克" if delta_g is not None else ""
        return f"已完成 {part} 参数修改并保存为版本 {vid}。{ch_txt}{delta_txt}。"

    if intent in ("create_solid", "create_surface") and exec_res.get("ok"):
        pname = exec_res.get("part_name") or "新零件"
        meas = exec_res.get("measure") or {}
        mass_g = meas.get("mass_g")
        mass_txt = f"，估算质量 {mass_g} 克" if mass_g is not None else ""
        kind_txt = "参数化实体零件" if intent == "create_solid" else "创成式曲面零件"
        return f"已在 CATIA 中成功生成{kind_txt} {pname}{mass_txt}，现已入库，可直接语音改参。"

    if intent == "rollback" and exec_res.get("ok"):
        pname = exec_res.get("part_name") or "零件"
        vid = exec_res.get("rolled_back_to") or ""
        return f"已将 {pname} 回滚至版本 {vid}。"

    ans = str(state.get("answer", ""))
    cleaned = _clean_markdown_for_speech(ans)
    if len(cleaned) > 150:
        cleaned = cleaned[:148].rstrip("，、 ") + "。"
    return cleaned


class SpeechSynthesizer:
    """Dual-engine Chinese TTS: Edge-TTS neural voice primary + Windows SAPI offline fallback."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        settings = load_settings()
        paths = settings.get("paths", {})
        self.cache_dir = cache_dir or resolve_path(paths.get("voice_cache_dir", "workspace/voice_cache"))
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _prune_cache(self, keep: int = 25) -> None:
        files = sorted(
            [p for p in self.cache_dir.glob("tts_*") if p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[keep:]:
            try:
                old.unlink()
            except Exception:
                pass

    def _synth_edge_tts(self, text: str, voice: str, out_mp3: Path) -> Path:
        import edge_tts

        async def _run() -> None:
            comm = edge_tts.Communicate(text, voice=voice)
            await comm.save(str(out_mp3))

        asyncio.run(asyncio.wait_for(_run(), timeout=12.0))
        if not out_mp3.exists() or out_mp3.stat().st_size == 0:
            raise RuntimeError("Edge-TTS 未生成有效音频文件")
        return out_mp3

    def _synth_sapi_wav(self, text: str, out_wav: Path) -> Path:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            for v in speaker.GetVoices():
                desc = str(v.GetDescription())
                if "Chinese" in desc or "Huihui" in desc or "中文" in desc:
                    speaker.Voice = v
                    break
            stream = win32com.client.Dispatch("SAPI.SpFileStream")
            stream.Open(str(out_wav), 3, False)  # SSFMCreateForWrite = 3
            try:
                speaker.AudioOutputStream = stream
                speaker.Speak(text)
            finally:
                stream.Close()
        finally:
            pythoncom.CoUninitialize()

        if not out_wav.exists() or out_wav.stat().st_size <= 44:
            raise RuntimeError("Windows SAPI 未生成有效 WAV 文件")
        return out_wav

    def synthesize_to_file(
        self,
        text: str,
        voice: str | None = None,
        engine: str | None = None,
    ) -> dict[str, Any]:
        settings = load_settings()
        vcfg = settings.get("voice", {})
        clean_text = format_for_speech(text)
        if not clean_text:
            return {"ok": False, "error": "无可播报内容", "path": "", "engine": "", "text": ""}

        target_engine = (engine or str(vcfg.get("tts_engine", "edge-tts"))).lower()
        target_voice = voice or str(vcfg.get("tts_voice", "zh-CN-XiaoxiaoNeural"))
        stamp = f"{int(time.time())}_{uuid.uuid4().hex[:6]}"
        self._prune_cache()

        if target_engine != "sapi":
            out_mp3 = self.cache_dir / f"tts_{stamp}.mp3"
            try:
                self._synth_edge_tts(clean_text, target_voice, out_mp3)
                return {
                    "ok": True,
                    "path": str(out_mp3),
                    "engine": "edge-tts",
                    "voice": target_voice,
                    "text": clean_text,
                }
            except Exception as edge_err:
                if out_mp3.exists():
                    try:
                        out_mp3.unlink()
                    except Exception:
                        pass
                # Automatic offline fallback to Windows SAPI
                out_wav = self.cache_dir / f"tts_{stamp}.wav"
                try:
                    self._synth_sapi_wav(clean_text, out_wav)
                    return {
                        "ok": True,
                        "path": str(out_wav),
                        "engine": "sapi_fallback",
                        "fallback_reason": str(edge_err),
                        "text": clean_text,
                    }
                except Exception as sapi_err:
                    return {
                        "ok": False,
                        "error": f"Edge-TTS 与 SAPI 均失败: {edge_err} | {sapi_err}",
                        "path": "",
                        "engine": "none",
                        "text": clean_text,
                    }

        out_wav = self.cache_dir / f"tts_{stamp}.wav"
        try:
            self._synth_sapi_wav(clean_text, out_wav)
            return {
                "ok": True,
                "path": str(out_wav),
                "engine": "sapi",
                "text": clean_text,
            }
        except Exception as sapi_err:
            return {
                "ok": False,
                "error": f"SAPI 合成失败: {sapi_err}",
                "path": "",
                "engine": "sapi",
                "text": clean_text,
            }
