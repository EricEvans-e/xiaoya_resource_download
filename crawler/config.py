"""Configuration management for the Xiaoya crawler."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Platform constants
BASE_URL = "https://nankai.ai-augmented.com"
OSS_BASE = "https://aia-publication.oss-cn-shanghai.aliyuncs.com"
SEE_SIGN_URL_PATH = "/api/jw-starcmooc/oss/seeSignUrl"

# Default config values
_DEFAULTS: dict[str, Any] = {
    "cookie": "",
    "course_url": "",
    "output_dir": "downloads",
    "method": "auto",
    "browser": {
        "headless": True,
        "viewport_width": 1920,
        "viewport_height": 1080,
        "wait_after_scroll_ms": 1500,
    },
    "download": {
        "concurrency": 4,
        "retry": 3,
        "timeout": 60,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge *override* into *base*, returning a new dict."""
    merged = base.copy()
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load configuration from a JSON file, merged over sensible defaults.

    Parameters
    ----------
    path:
        Path to a JSON config file.  When *None*, looks for ``config.json``
        in the current working directory.

    Returns
    -------
    dict
        The fully-merged configuration dictionary.
    """
    config_path = Path(path) if path is not None else Path.cwd() / "config.json"

    if config_path.exists():
        with open(config_path, encoding="utf-8") as fh:
            user_cfg: dict[str, Any] = json.load(fh)
    else:
        user_cfg = {}

    return _deep_merge(_DEFAULTS, user_cfg)
