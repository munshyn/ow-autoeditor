from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

import sys


def _find_root() -> Path:
    """Folder holding config.yaml. For the packaged .exe: the first parent folder that has one."""
    if getattr(sys, "frozen", False):
        for d in Path(sys.executable).resolve().parents:
            if (d / "config.yaml").exists():
                return d
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _find_root()


class Config(dict):
    """dict with attribute-style access and project-relative path helper."""

    def __getattr__(self, key: str) -> Any:
        try:
            value = self[key]
        except KeyError as e:
            raise AttributeError(key) from e
        return Config(value) if isinstance(value, dict) else value

    def path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else ROOT / p


def _merge(base: dict, patch: dict) -> dict:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def settings_file(cfg: Config) -> Path:
    return cfg.path(cfg["data_dir"]) / "settings.json"


def save_settings(cfg: Config, patch: dict) -> None:
    """Apply changes made in the app's Settings page (kept in data/settings.json, over config.yaml)."""
    import json

    f = settings_file(cfg)
    saved = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    f.write_text(json.dumps(_merge(saved, patch), indent=2, ensure_ascii=False), encoding="utf-8")
    _merge(cfg, patch)
    for folder in cfg.get("folders", {}).values():
        cfg.path(folder).mkdir(parents=True, exist_ok=True)


def load_config(path: str | Path | None = None) -> Config:
    import json

    path = Path(path) if path else ROOT / "config.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = Config(yaml.safe_load(f))
    if settings_file(cfg).exists():
        _merge(cfg, json.loads(settings_file(cfg).read_text(encoding="utf-8")))
    data = cfg.path(cfg["data_dir"])
    (data / "shorts").mkdir(parents=True, exist_ok=True)
    (data / "thumbs").mkdir(parents=True, exist_ok=True)
    for folder in cfg.get("folders", {}).values():
        cfg.path(folder).mkdir(parents=True, exist_ok=True)
    return cfg
