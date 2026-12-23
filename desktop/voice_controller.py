from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal

from backend.config import load_settings, resolve_path
from backend.voice import AudioRecorder, SpeechRecognizer, SpeechSynthesizer, format_for_speech


class _ASRThread(QThread):
    completed = Signal(dict)

    def __init__(self, recognizer: SpeechRecognizer, wav_path: Path, language: str = "zh") -> None:
        super().__init__()
        self.recognizer = recognizer
        self.wav_path = wav_path
        self.language = language

    def run(self) -> None:
        res = self.recognizer.transcribe_file(self.wav_path, language=self.language)
        self.completed.emit(res)


class _TTSThread(QThread):
    completed = Signal(dict)

    def __init__(self, synth: SpeechSynthesizer, text: str) -> None:
        super().__init__()
        self.synth = synth
        self.text = text

    def run(self) -> None:
        res = self.synth.synthesize_to_file(self.text)
        self.completed.emit(res)


class VoiceController(QObject):
    """Coordinates microphone recording, Faster-Whisper ASR, Edge-TTS/SAPI synthesis, and playback."""

    recording_changed = Signal(bool, float, float)  # recording, elapsed_sec, level
    asr_busy_changed = Signal(bool, str)
    transcript_ready = Signal(str, bool)  # text, auto_send
    tts_speaking_changed = Signal(bool)
    voice_error = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.recorder = AudioRecorder()
        self.recognizer = SpeechRecognizer()
        self.synthesizer = SpeechSynthesizer()
        self._asr_thread: _ASRThread | None = None
        self._tts_thread: _TTSThread | None = None

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(120)
        self._rec_timer.timeout.connect(self._on_rec_tick)

        self._player: Any = None
        self._audio_out: Any = None
        self._closing = False
        self._play_when_ready = False

    def _init_media_player(self) -> None:
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._audio_out = QAudioOutput(self)
            self._audio_out.setVolume(0.9)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.playbackStateChanged.connect(self._on_playback_state_changed)
        except Exception:
            self._player = None
            self._audio_out = None

    def _on_playback_state_changed(self, state: Any) -> None:
        try:
            from PySide6.QtMultimedia import QMediaPlayer

            speaking = state == QMediaPlayer.PlaybackState.PlayingState
            self.tts_speaking_changed.emit(speaking)
        except Exception:
            pass

    def toggle_recording(self, should_record: bool) -> None:
        if should_record:
            if self.recorder.is_recording:
                return
            self.stop_speaking()
            try:
                self.recorder.start()
                self._rec_timer.start()
                self.recording_changed.emit(True, 0.0, 0.0)
            except Exception as exc:
                self.recording_changed.emit(False, 0.0, 0.0)
                self.voice_error.emit(str(exc))
        else:
            if not self.recorder.is_recording:
                return
            self._rec_timer.stop()
            settings = load_settings()
            cache_dir = resolve_path(settings["paths"].get("voice_cache_dir", "workspace/voice_cache"))
            wav_path = cache_dir / f"mic_{datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
            try:
                saved_path, _dur = self.recorder.stop_and_save(wav_path)
            except Exception as exc:
                self.recording_changed.emit(False, 0.0, 0.0)
                self.voice_error.emit(str(exc))
                return

            self.recording_changed.emit(False, 0.0, 0.0)
            self.asr_busy_changed.emit(True, "⏳ Whisper 识别中…")
            lang = str(settings.get("voice", {}).get("language", "zh"))
            self._asr_thread = _ASRThread(self.recognizer, saved_path, language=lang)
            self._asr_thread.completed.connect(self._on_asr_completed)
            self._asr_thread.start()

    def _on_rec_tick(self) -> None:
        if self.recorder.is_recording:
            self.recording_changed.emit(True, self.recorder.elapsed_sec, self.recorder.current_level)
            if self.recorder.elapsed_sec >= 30.0:
                self.toggle_recording(False)

    def _on_asr_completed(self, res: dict[str, Any]) -> None:
        if self._closing:
            return
        self.asr_busy_changed.emit(False, "")
        if not res.get("ok"):
            self.voice_error.emit(str(res.get("error", "语音识别失败")))
            return
        txt = str(res.get("text", "")).strip()
        if not txt:
            self.voice_error.emit("未能识别出有效语音文字，请靠近麦克风重试。")
            return
        auto_send = bool(load_settings().get("voice", {}).get("auto_send", True))
        self.transcript_ready.emit(txt, auto_send)

    def speak_run_result(self, state: dict[str, Any]) -> None:
        if not bool(load_settings().get("voice", {}).get("tts_enabled", True)):
            return
        speech = format_for_speech(state)
        if speech:
            self.speak_text(speech)

    def test_tts(self) -> None:
        self.speak_text("你好，我是 CATIAgent，你的 CATIA V5 设计助手。语音播报正常。")

    def speak_text(self, text: str) -> None:
        clean = format_for_speech(text)
        if not clean or self._closing:
            return
        if self._tts_thread is not None and self._tts_thread.isRunning():
            return
        self.stop_speaking()
        if self._player is None:
            self._init_media_player()
        self._play_when_ready = True
        self.tts_speaking_changed.emit(True)
        self._tts_thread = _TTSThread(self.synthesizer, clean)
        self._tts_thread.completed.connect(self._on_tts_ready)
        self._tts_thread.start()

    def _on_tts_ready(self, res: dict[str, Any]) -> None:
        if not self._play_when_ready or self.sender() is not self._tts_thread:
            return
        if not res.get("ok"):
            self.tts_speaking_changed.emit(False)
            return
        fpath = res.get("path", "")
        if self._player is not None and fpath and Path(fpath).exists():
            try:
                self._player.setSource(QUrl.fromLocalFile(fpath))
                self._player.play()
                return
            except Exception:
                pass
        self.tts_speaking_changed.emit(False)

    def stop_speaking(self) -> None:
        self._play_when_ready = False
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self.tts_speaking_changed.emit(False)

    def shutdown(self) -> bool:
        self._closing = True
        self._rec_timer.stop()
        self.recorder.abort()
        self.stop_speaking()
        return all(t is None or t.wait(150) for t in (self._asr_thread, self._tts_thread))
