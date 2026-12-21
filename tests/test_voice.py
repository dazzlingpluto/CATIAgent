from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.voice.asr import AudioRecorder, SpeechRecognizer, normalize_cad_transcript  # noqa: E402
from backend.voice.tts import SpeechSynthesizer, format_for_speech  # noqa: E402


def test_normalize_cad_transcript() -> None:
    assert normalize_cad_transcript("把副翼翼肋壁厚改成八毫米。") == "把副翼翼肋壁厚改成 8 mm"
    assert normalize_cad_transcript("用纳卡二四一二生成机翼蒙皮，加厚两毫米") == "用 NACA 2412 生成机翼蒙皮，加厚 2 mm"
    assert normalize_cad_transcript("把起落架翼肋的壁厚改成零点五毫米") == "把起落架翼肋的壁厚改成 0.5 mm"
    assert normalize_cad_transcript("副翼翼肋切槽阵列数改成七个") == "副翼翼肋切槽阵列数改成 7 个"


def test_format_for_speech() -> None:
    s_mod = format_for_speech(
        {
            "intent": "modify",
            "target": {"part": "gear_rib"},
            "exec_result": {
                "ok": True,
                "version_id": "v002",
                "mass_delta_g": -12.4,
                "semantic_changes": {
                    "Web_Thickness": {"display_name": "腹板壁厚", "after": 8.0, "unit": "mm"}
                },
            },
        }
    )
    assert "gear_rib" in s_mod
    assert "v002" in s_mod
    assert "8.0 毫米" in s_mod

    s_rej = format_for_speech(
        {
            "intent": "modify",
            "reviews": {
                "process": {
                    "passed": False,
                    "issues": [{"message": "[RIB-T-01] 壁厚低于 2.0 mm", "suggestion": 2.0}],
                }
            },
        }
    )
    assert "拦截" in s_rej
    assert "2.0" in s_rej


def test_sapi_offline_tts_synthesizes_wav(tmp_path: Path) -> None:
    synth = SpeechSynthesizer(cache_dir=tmp_path)
    res = synth.synthesize_to_file("副翼翼肋修改完成，壁厚已更新为 8 毫米。", engine="sapi")
    assert res["ok"] is True
    out = Path(res["path"])
    assert out.exists()
    assert out.suffix == ".wav"
    assert out.stat().st_size > 1000


def test_voice_imports_ready() -> None:
    rec = AudioRecorder()
    assert rec.is_recording is False
    asr = SpeechRecognizer(model_size="tiny")
    assert asr.model_size == "tiny"
