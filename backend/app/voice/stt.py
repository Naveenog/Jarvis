from __future__ import annotations

import asyncio
import logging
import threading

import numpy as np

from ..config import MODELS_DIR, config
from ..hub import Hub
from .audio_utils import prepare_for_stt, rms

log = logging.getLogger("jarvis.stt")


class STT:
    """faster-whisper wrapper with lazy loading and Tamil/English support."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.model = None
        self.device = "cpu"
        self.state = "idle"  # idle | loading | ready | error
        self.error = ""
        self._lock = threading.Lock()

    async def load(self) -> None:
        if self.state in ("loading", "ready"):
            return
        self.state = "loading"
        await self.hub.broadcast({"type": "status", "stt": "loading"})
        try:
            await asyncio.to_thread(self._load_sync)
            self.state = "ready"
            await self.hub.broadcast(
                {"type": "status", "stt": "ready", "detail": f"{self.device}"}
            )
        except Exception as exc:  # model download / CUDA failure
            self.state = "error"
            self.error = str(exc)
            await self.hub.broadcast({"type": "status", "stt": "error", "detail": str(exc)})

    def _cpu_threads(self) -> int:
        try:
            return max(1, min(32, int(getattr(config.stt, "cpu_threads", 12))))
        except Exception:
            return 12

    def _load_sync(self) -> None:
        from faster_whisper import WhisperModel

        device = config.stt.device
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        compute = config.stt.compute_type
        if device == "cpu" and compute.endswith("float16"):
            compute = "int8"
        if device == "cuda":
            # CTranslate2 4.x links against CUDA 12. A newer toolkit can be
            # installed without the CUDA 12 runtime, which only fails at the
            # first inference. Probe for the library so we can start on CPU.
            try:
                import ctypes

                ctypes.CDLL("libcublas.so.12")
            except OSError as exc:
                log.warning("CUDA 12 runtime not found (%s); using CPU Whisper", exc)
                device = "cpu"
                compute = "int8"
        try:
            self.model = WhisperModel(
                config.stt.model,
                device=device,
                compute_type=compute,
                cpu_threads=self._cpu_threads(),
                download_root=str(MODELS_DIR / "whisper"),
            )
            self.device = device
        except Exception as exc:
            if device != "cuda":
                raise
            # Some CUDA installs cannot load cuBLAS/cuDNN; CPU int8 is plenty fast
            # for short push-to-talk clips.
            log.warning("CUDA Whisper load failed (%s); falling back to CPU", exc)
            self.model = WhisperModel(
                config.stt.model,
                device="cpu",
                compute_type="int8",
                cpu_threads=self._cpu_threads(),
                download_root=str(MODELS_DIR / "whisper"),
            )
            self.device = "cpu"

    def _load_cpu(self) -> None:
        from faster_whisper import WhisperModel

        log.warning("CUDA inference failed; reloading Whisper on CPU")
        self.model = WhisperModel(
            config.stt.model,
            device="cpu",
            compute_type="int8",
            cpu_threads=self._cpu_threads(),
            download_root=str(MODELS_DIR / "whisper"),
        )
        self.device = "cpu"

    async def transcribe(self, audio: np.ndarray) -> tuple[str, str]:
        if self.model is None:
            await self.load()
        if self.model is None:
            raise RuntimeError(self.error or "Speech model is not available")
        return await asyncio.to_thread(self._transcribe_sync, audio)

    def _allowed_languages(self) -> list[str]:
        raw = getattr(config.stt, "languages", ["en", "ta"])
        if isinstance(raw, str):
            raw = [raw]
        return [str(lang).lower() for lang in raw]

    def _pick_language(self, audio: np.ndarray) -> str | None:
        forced = str(config.stt.language or "auto").lower()
        if forced != "auto":
            return forced
        allowed = self._allowed_languages()
        if not allowed:
            return None
        try:
            _, _, all_probs = self.model.detect_language(audio)
            probs = {lang: prob for lang, prob in all_probs}
            best = max(allowed, key=lambda lang: probs.get(lang, 0.0))
            # Pick a configured language even when Whisper's raw top guess is a
            # related script (Tamil is often misdetected as Malayalam).
            log.debug(
                "language probabilities: %s -> %s",
                ", ".join(f"{lang}={probs.get(lang, 0.0):.2f}" for lang in allowed),
                best,
            )
            return best
        except Exception as exc:
            log.warning("language detection failed (%s); letting Whisper decide", exc)
            return None

    def _do_transcribe(self, audio: np.ndarray, language: str | None) -> tuple[str, str]:
        beam_size = max(1, int(getattr(config.stt, "beam_size", 5)))
        prompt = None
        if language == "ta":
            prompt = "ஜார்விஸ்."
        elif language == "en":
            prompt = "Jarvis."
        segments, info = self.model.transcribe(
            audio,
            language=language,
            beam_size=beam_size,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.35,
                "min_speech_duration_ms": 180,
                "min_silence_duration_ms": 300,
                "speech_pad_ms": 250,
            },
            initial_prompt=prompt,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return text, getattr(info, "language", language or "en")

    def _transcribe_sync(self, audio: np.ndarray) -> tuple[str, str]:
        with self._lock:
            raw_level = rms(audio)
            audio = prepare_for_stt(audio)
            language = self._pick_language(audio)
            log.info(
                "transcribing %.2fs (rms %.4f -> %.4f, language=%s)",
                audio.size / 16000,
                raw_level,
                rms(audio),
                language or "auto",
            )
            try:
                return self._do_transcribe(audio, language)
            except Exception as exc:
                message = str(exc).lower()
                cuda_problem = (
                    self.device == "cuda"
                    and ("cublas" in message or "cudnn" in message or "cannot be loaded" in message)
                )
                if not cuda_problem:
                    raise
                self._load_cpu()
                return self._do_transcribe(audio, language)
