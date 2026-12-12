#!/usr/bin/env python3
"""Set a safe hardware capture gain for the built-in microphone.

The ALC257 input on this laptop exposes a very coarse boost curve.  At the
default PipeWire source volume the codec was running at +30 dB capture and
+20 dB internal-mic boost (+50 dB total), which clips almost every sample
before Whisper ever sees it.

This helper talks to ALSA directly, so PipeWire's volume slider cannot turn
the analog gain back into a square wave.  The application applies the missing
level in software (see audio_utils.prepare_for_stt).
"""

from __future__ import annotations

import argparse
import ctypes as C
import sys
from ctypes.util import find_library

# +6.75 dB analog capture, no internal boost, 0 dB digital capture.
DEFAULT_CAPTURE = 32
DEFAULT_BOOST = 0
DEFAULT_DIGITAL = 60

Opaque = C.c_void_p
Long = C.c_long
Int = C.c_int
Pointer = C.POINTER


def _open_mixer(card: str):
    libname = find_library("asound")
    if not libname:
        raise RuntimeError("libasound is not installed")
    lib = C.CDLL(libname)

    lib.snd_mixer_open.argtypes = [Pointer(Opaque), Int]
    lib.snd_mixer_open.restype = Int
    lib.snd_mixer_attach.argtypes = [Opaque, C.c_char_p]
    lib.snd_mixer_attach.restype = Int
    lib.snd_mixer_selem_register.argtypes = [Opaque, Opaque, Opaque]
    lib.snd_mixer_selem_register.restype = Int
    lib.snd_mixer_load.argtypes = [Opaque]
    lib.snd_mixer_load.restype = Int
    lib.snd_mixer_first_elem.argtypes = [Opaque]
    lib.snd_mixer_first_elem.restype = Opaque
    lib.snd_mixer_elem_next.argtypes = [Opaque]
    lib.snd_mixer_elem_next.restype = Opaque
    lib.snd_mixer_selem_get_name.argtypes = [Opaque]
    lib.snd_mixer_selem_get_name.restype = C.c_char_p
    lib.snd_mixer_selem_get_capture_volume.argtypes = [Opaque, Int, Pointer(Long)]
    lib.snd_mixer_selem_get_capture_volume.restype = Int
    lib.snd_mixer_selem_get_capture_dB.argtypes = [Opaque, Int, Pointer(Long)]
    lib.snd_mixer_selem_get_capture_dB.restype = Int
    lib.snd_mixer_selem_set_capture_volume_all.argtypes = [Opaque, Long]
    lib.snd_mixer_selem_set_capture_volume_all.restype = Int

    mixer = Opaque()
    if lib.snd_mixer_open(C.byref(mixer), 0) != 0:
        raise RuntimeError("could not open ALSA mixer")
    if lib.snd_mixer_attach(mixer, f"hw:{card}".encode()) != 0:
        raise RuntimeError(f"could not attach to ALSA card hw:{card}")
    if lib.snd_mixer_selem_register(mixer, None, None) != 0:
        raise RuntimeError("could not register ALSA mixer elements")
    if lib.snd_mixer_load(mixer) != 0:
        raise RuntimeError("could not load ALSA mixer elements")
    return lib, mixer


def _elements(lib, mixer):
    elem = lib.snd_mixer_first_elem(mixer)
    while elem:
        yield elem
        elem = lib.snd_mixer_elem_next(elem)


def _find(lib, mixer, name: str):
    for elem in _elements(lib, mixer):
        if lib.snd_mixer_selem_get_name(elem).decode() == name:
            return elem
    return None


def _get(lib, elem) -> tuple[int, float]:
    value = Long()
    db = Long()
    lib.snd_mixer_selem_get_capture_volume(elem, 0, C.byref(value))
    lib.snd_mixer_selem_get_capture_dB(elem, 0, C.byref(db))
    return value.value, db.value / 100.0


def _set(lib, mixer, name: str, value: int, required: bool = True) -> bool:
    elem = _find(lib, mixer, name)
    if elem is None:
        msg = f"ALSA control not found: {name}"
        if required:
            raise RuntimeError(msg)
        print(f"mic-gain: {msg} (skipped)", file=sys.stderr)
        return False
    if lib.snd_mixer_selem_set_capture_volume_all(elem, value) != 0:
        msg = f"could not set {name}={value}"
        if required:
            raise RuntimeError(msg)
        print(f"mic-gain: {msg} (skipped)", file=sys.stderr)
        return False
    return True


def _report(lib, mixer) -> None:
    for name in ("Capture", "Internal Mic Boost", "Digital"):
        elem = _find(lib, mixer, name)
        if elem is None:
            print(f"{name}: missing")
            continue
        value, db = _get(lib, elem)
        print(f"{name}: {value} ({db:+.2f} dB)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", default="0", help="ALSA card index (default: 0)")
    parser.add_argument("--capture", type=int, default=DEFAULT_CAPTURE)
    parser.add_argument("--boost", type=int, default=DEFAULT_BOOST)
    parser.add_argument("--digital", type=int, default=DEFAULT_DIGITAL)
    parser.add_argument("--status", action="store_true", help="show levels and exit")
    args = parser.parse_args()

    try:
        lib, mixer = _open_mixer(args.card)
        if args.status:
            _report(lib, mixer)
            return 0
        _set(lib, mixer, "Capture", args.capture, required=True)
        _set(lib, mixer, "Internal Mic Boost", args.boost, required=True)
        _set(lib, mixer, "Digital", args.digital, required=False)
        _report(lib, mixer)
        return 0
    except Exception as exc:
        print(f"mic-gain: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
