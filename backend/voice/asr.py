from __future__ import annotations

import os
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from backend.config import load_settings, resolve_path

CAD_INITIAL_PROMPT = (
    "翼智 CATIA 航空结构设计指令：副翼翼肋、起落架翼肋、弹舱翼肋、液压翼肋、蒙皮、主梁、销钉、"
    "法兰盘、壁厚、减轻孔、切槽阵列、截切偏移、NACA 2412 翼型、根弦、梢弦、展长、后掠角、毫米、撤销上一步。"
)

_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def _cn_int_to_int(s: str) -> int | None:
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    cur = 0
    has_unit = False
    for ch in s:
        if ch in _CN_DIGITS:
            cur = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            has_unit = True
            u = _CN_UNITS[ch]
            if cur == 0 and u == 10:
                cur = 1
            total += cur * u
            cur = 0
        else:
            return None
    if not has_unit and len(s) > 1:
        # Digit-by-digit sequence like "二四一二" -> 2412
        digits = [str(_CN_DIGITS[c]) for c in s if c in _CN_DIGITS]
        return int("".join(digits)) if len(digits) == len(s) else None
    return total + cur


def _cn_num_to_str(raw: str) -> str | None:
    if "点" in raw:
        parts = raw.split("点", 1)
        int_v = _cn_int_to_int(parts[0]) if parts[0] else 0
        if int_v is None:
            return None
        frac_digits = []
        for ch in parts[1]:
            if ch in _CN_DIGITS:
                frac_digits.append(str(_CN_DIGITS[ch]))
            elif ch.isdigit():
                frac_digits.append(ch)
            else:
                return None
        if not frac_digits:
            return str(int_v)
        return f"{int_v}.{''.join(frac_digits)}"
    iv = _cn_int_to_int(raw)
    return str(iv) if iv is not None else None


def normalize_cad_transcript(text: str) -> str:
    """Normalize Whisper Chinese speech output into clean CAD command text."""
    s = (text or "").strip()
    if not s:
        return ""

    # Common CAD homophone fixes
    homophones = [
        (r"(?:纳卡|那卡|那喀|拉卡)\s*", " NACA "),
        (r"副一翼肋|复翼翼肋", "副翼翼肋"),
        (r"一肋|翼勒", "翼肋"),
        (r"法蓝盘|法拉盘", "法兰盘"),
        (r"消钉|肖钉", "销钉"),
        (r"壁后", "壁厚"),
        (r"千分之|百分之", ""),
    ]
    for pat, repl in homophones:
        s = re.sub(pat, repl, s, flags=re.IGNORECASE)

    # NACA 4-digit spoken code (e.g., "NACA 二四一二" -> "NACA 2412")
    def _naca_repl(m: re.Match[str]) -> str:
        code_raw = m.group(1)
        out = []
        for ch in code_raw:
            if ch in _CN_DIGITS:
                out.append(str(_CN_DIGITS[ch]))
            elif ch.isdigit():
                out.append(ch)
        return f" NACA {''.join(out)} "

    s = re.sub(r"NACA\s*([零〇一二两三四五六七八九0-9]{4})", _naca_repl, s, flags=re.IGNORECASE)

    # Spoken Chinese numbers followed by CAD units/nouns
    cn_num_pat = r"([零〇一二两三四五六七八九十百千点0-9]+)\s*(毫米|厘米|度|个|段|孔|mm|cm)"

    def _unit_num_repl(m: re.Match[str]) -> str:
        num_str = m.group(1)
        unit = m.group(2)
        converted = _cn_num_to_str(num_str) if not re.fullmatch(r"\d+(?:\.\d+)?", num_str) else num_str
        val = converted if converted is not None else num_str
        if unit == "毫米":
            return f" {val} mm"
        if unit == "厘米":
            return f" {val} cm"
        if unit in ("mm", "cm"):
            return f" {val} {unit}"
        return f" {val} {unit}"

    s = re.sub(cn_num_pat, _unit_num_repl, s, flags=re.IGNORECASE)

    # Normalize standalone units and spacing
    s = s.replace("毫米", " mm").replace("厘米", " cm")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"[。，；,.]+$", "", s).strip()
    return s


class AudioRecorder:
    """Thread-safe 16kHz mono PCM microphone recorder using sounddevice."""

    SAMPLE_RATE = 16000
    CHANNELS = 1

    def __init__(self) -> None:
        self._stream: Any = None
        self._frames: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._recording = False
        self._start_ts = 0.0
        self._level = 0.0
        self._level_cb: Callable[[float], None] | None = None

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def elapsed_sec(self) -> float:
        if not self._recording:
            return 0.0
        return max(0.0, time.perf_counter() - self._start_ts)

    @property
    def current_level(self) -> float:
        return self._level

    def start(self, on_level: Callable[[float], None] | None = None) -> None:
        import sounddevice as sd

        if self._recording:
            return
        with self._lock:
            self._frames = []
        self._level = 0.0
        self._level_cb = on_level

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            chunk = indata.copy()
            with self._lock:
                self._frames.append(chunk)
            rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)) / 32768.0)
            self._level = min(1.0, rms * 6.0)
            if self._level_cb is not None:
                try:
                    self._level_cb(self._level)
                except Exception:
                    pass

        try:
            self._stream = sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=self.CHANNELS,
                dtype="int16",
                callback=_callback,
            )
            self._stream.start()
            self._start_ts = time.perf_counter()
            self._recording = True
        except Exception as exc:
            self._stream = None
            self._recording = False
            raise RuntimeError(f"无法打开麦克风设备，请检查系统录音权限或麦克风连接：{exc}") from exc

    def stop_and_save(self, out_wav: Path) -> tuple[Path, float]:
        if not self._recording:
            raise RuntimeError("当前未处于录音状态。")
        duration = self.elapsed_sec
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None

        with self._lock:
            if not self._frames:
                raise RuntimeError("未采集到有效音频数据，请重试。")
            audio = np.concatenate(self._frames, axis=0)
            self._frames = []

        actual_sec = len(audio) / float(self.SAMPLE_RATE)
        if actual_sec < 0.25:
            raise RuntimeError("录音时间过短（小于 0.3 秒），请按住或稍长说话后再结束。")

        out_wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(self.CHANNELS)
            wf.setsampwidth(2)  # int16
            wf.setframerate(self.SAMPLE_RATE)
            wf.writeframes(audio.tobytes())

        return out_wav, round(max(duration, actual_sec), 2)

    def abort(self) -> None:
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        with self._lock:
            self._frames = []


class SpeechRecognizer:
    """Lazy-loaded Faster-Whisper offline Chinese speech recognizer."""

    def __init__(self, model_size: str | None = None, models_dir: Path | None = None) -> None:
        settings = load_settings()
        voice_cfg = settings.get("voice", {})
        paths_cfg = settings.get("paths", {})
        self.model_size = model_size or str(voice_cfg.get("whisper_model", "base"))
        self.models_dir = models_dir or resolve_path(
            paths_cfg.get("whisper_models_dir", "workspace/models/whisper")
        )
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._model: Any = None
        self._loaded_size: str = ""
        self._lock = threading.Lock()

    def _get_model(self, model_size: str | None = None) -> Any:
        target_size = model_size or str(
            load_settings().get("voice", {}).get("whisper_model", self.model_size)
        )
        with self._lock:
            if self._model is not None and self._loaded_size == target_size:
                return self._model
            from faster_whisper import WhisperModel

            try:
                self._model = WhisperModel(
                    target_size,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(self.models_dir),
                )
            except Exception:
                os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
                self._model = WhisperModel(
                    target_size,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(self.models_dir),
                )
            self._loaded_size = target_size
            return self._model

    def transcribe_file(
        self,
        audio_path: str | Path,
        language: str = "zh",
        model_size: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        p = Path(audio_path)
        if not p.exists():
            return {"ok": False, "error": f"音频文件不存在: {p}", "text": "", "raw_text": ""}
        try:
            model = self._get_model(model_size=model_size)
            segments, _info = model.transcribe(
                str(p),
                language=language,
                beam_size=3,
                vad_filter=True,
                initial_prompt=CAD_INITIAL_PROMPT,
            )
            raw_text = "".join(seg.text for seg in segments).strip()
            norm_text = normalize_cad_transcript(raw_text)
            return {
                "ok": True,
                "raw_text": raw_text,
                "text": norm_text or raw_text,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "model": self._loaded_size,
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": f"语音识别失败: {exc}",
                "raw_text": "",
                "text": "",
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
