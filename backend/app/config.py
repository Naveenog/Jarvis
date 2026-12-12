from __future__ import annotations

import os
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
VOICES_DIR = ROOT / "voices"
MODELS_DIR = ROOT / "models"


class Section(dict):
    """dict with attribute access so config.llm.provider reads naturally."""

    def __getattr__(self, key: str):
        try:
            value = self[key]
        except KeyError as exc:  # pragma: no cover - misconfiguration
            raise AttributeError(key) from exc
        return Section(value) if isinstance(value, dict) else value


def _section(value):
    if isinstance(value, dict):
        return Section({k: _section(v) for k, v in value.items()})
    return value


def load_config() -> Section:
    path = Path(os.environ.get("JARVIS_CONFIG", ROOT / "config.toml"))
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    cfg = _section(raw)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    return cfg


def resolve_path(value: str | Path) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else (ROOT / p)


config = load_config()
