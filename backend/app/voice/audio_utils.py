from __future__ import annotations

import re

import numpy as np

SAMPLE_RATE = 16000
FRAME = 320  # 20 ms


def trim_silence(audio: np.ndarray, threshold: float = 0.003) -> np.ndarray:
    """Drop leading/trailing silence with generous padding so words are not clipped."""
    if audio.size < FRAME * 4:
        return audio
    frames = audio[: len(audio) - (len(audio) % FRAME)].reshape(-1, FRAME)
    energy = np.sqrt(np.mean(frames.astype(np.float32) ** 2, axis=1))
    peak = float(energy.max())
    if peak <= 1e-5:
        return audio[:0]
    # A ratio-based cutoff follows the speaker's level; the absolute floor
    # keeps a quiet built-in mic from losing the first and last syllables.
    cutoff = max(threshold, peak * 0.035)
    voiced = np.where(energy > cutoff)[0]
    if voiced.size == 0:
        return audio[:0]
    start = max(0, int(voiced[0]) - 10)
    end = min(len(frames), int(voiced[-1]) + 16)
    return audio[start * FRAME : end * FRAME]


def tamil_ratio(text: str) -> float:
    if not text:
        return 0.0
    tamil = len(re.findall(r"[\u0B80-\u0BFF]", text))
    letters = len(re.findall(r"\w", text)) or 1
    return tamil / letters


def rms(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(audio.astype(np.float32) ** 2)))


def _highpass(x: np.ndarray, cutoff: float = 70.0) -> np.ndarray:
    """Remove DC/rumble with a cheap moving-average high-pass."""
    if x.size == 0:
        return x
    window = max(3, int(SAMPLE_RATE / max(20.0, cutoff)))
    if window >= x.size:
        return x - float(np.mean(x))
    baseline = np.convolve(x, np.ones(window, dtype=np.float32) / window, mode="same")
    return x - baseline


def prepare_for_stt(
    audio: np.ndarray,
    target_rms: float = 0.12,
    max_gain_db: float = 30.0,
    peak_ceiling: float = 0.97,
) -> np.ndarray:
    """Normalise a PTT clip before Whisper sees it.

    The built-in mic needs a low analog gain to avoid clipping, which leaves
    normal speech fairly quiet.  Whisper is much more reliable when the clip
    has a consistent level, so remove rumble/DC, apply up to ``max_gain_db`` of
    software gain, then limit the peak to leave a little headroom.
    """
    x = np.asarray(audio, dtype=np.float32)
    if x.size == 0:
        return x
    x = _highpass(x)
    level = rms(x)
    if level < 1e-6:
        return x

    gain = target_rms / level
    gain = min(gain, 10.0 ** (max_gain_db / 20.0))
    x = x * gain

    peak = float(np.max(np.abs(x)))
    if peak > peak_ceiling:
        x *= peak_ceiling / peak
    return x.astype(np.float32, copy=False)
