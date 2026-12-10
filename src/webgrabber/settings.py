"""应用配置与持久化。

配置写到平台标准位置：
- macOS:  ~/Library/Application Support/WebGrabber/config.json
- Windows: %APPDATA%\\WebGrabber\\config.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

APP_DIR_NAME = "WebGrabber"

DEFAULTS: dict[str, Any] = {
    "language": "zh-CN",
    "theme": "light",
    "last_save_dir": "",
    "window_geometry": "1000x780",
}


def config_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_DIR_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


class Settings:
    """极简配置容器，读写失败一律静默回退到默认值，不打断应用启动。"""

    def __init__(self) -> None:
        self._data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            raw = config_path().read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for key in DEFAULTS:
                    if key in parsed:
                        self._data[key] = parsed[key]
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        try:
            cfg = config_path()
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)
