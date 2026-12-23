from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.voice.asr import AudioRecorder, SpeechRecognizer, normalize_cad_transcript  # noqa: E402
from backend.voice.tts import SpeechSynthesizer, format_for_speech  # noqa: E402


def test_normalize_cad_transcript() -> None:
    assert normalize_cad_transcript("把支架壁厚改成八毫米。") == "把支架壁厚改成 8 mm"
    assert normalize_cad_transcript("把壳体的壁厚改成零点五毫米") == "把壳体的壁厚改成 0.5 mm"
    assert normalize_cad_transcript("切槽阵列数改成七个") == "切槽阵列数改成 7 个"


def test_format_for_speech() -> None:
    assert "体积 8 立方厘米" in format_for_speech({"answer": "**体积** 8 cm³"})
    assert "毫米" in format_for_speech("半径 20 mm")
    assert len(format_for_speech({"answer": "结果" * 500})) <= 180


def test_sapi_offline_tts_synthesizes_wav(tmp_path: Path) -> None:
    synth = SpeechSynthesizer(cache_dir=tmp_path)
    res = synth.synthesize_to_file("支架修改完成，壁厚已更新为 8 毫米。", engine="sapi")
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
