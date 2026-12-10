"""文件保存层。

修复原版两个关键缺陷：
1. 文件名未清洗 —— 原版直接把 URL 的 splitext 结果当扩展名，
   遇到 `a.jpg?w=800` 会写出非法文件名并抛 OSError。
2. 静默失败谎报成功 —— 原版捕获异常后继续循环，最后仍提示全部成功。
   这里改为逐张统计真实成败，并把失败原因带回界面。
"""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from .scraper import fetch_image_bytes

# 各平台文件名非法字符 + 控制字符
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WS = re.compile(r"\s+")

# 魔数 → 扩展名，用于纠正没有扩展名或扩展名错误的地址
_MAGIC = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tiff"),
    (b"MM\x00*", ".tiff"),
)

_VALID_EXT = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",
    ".tiff", ".tif", ".svg", ".avif", ".ico",
}


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """把任意字符串变成跨平台安全的文件名片段。"""
    cleaned = _ILLEGAL.sub("_", name)
    cleaned = _WS.sub("_", cleaned).strip("._")
    cleaned = cleaned[:max_len]
    # Windows 保留名
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *{f"COM{i}" for i in range(1, 10)},
        *{f"LPT{i}" for i in range(1, 10)},
    }
    if cleaned.upper() in reserved:
        cleaned = f"_{cleaned}"
    return cleaned or "untitled"


def guess_extension(url: str, data: bytes | None = None) -> str:
    """优先用魔数判定真实格式，其次看 URL 路径，最后查 Content-Type 猜测。"""
    if data:
        for magic, ext in _MAGIC:
            if data.startswith(magic):
                return ext
        # WebP: RIFF....WEBP
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        if data[:4] == b"\x00\x00\x01\x00":
            return ".ico"

    # 只取路径部分，丢弃 ?query 和 #fragment —— 这是原版报错的根因
    path = urlparse(url).path
    suffix = Path(unquote(path)).suffix.lower()
    if suffix == ".jpeg":
        return ".jpg"
    if suffix in _VALID_EXT:
        return suffix

    guessed = mimetypes.guess_extension(
        mimetypes.guess_type(url)[0] or ""
    )
    if guessed and guessed.lower() in _VALID_EXT:
        return ".jpg" if guessed.lower() == ".jpeg" else guessed.lower()

    return ".jpg"


@dataclass
class SaveReport:
    ok: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.ok + self.failed


def text_filename(title: str = "", url: str = "") -> str:
    """用页面标题派生出带时间戳的文件名，避免原版固定名互相覆盖。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = sanitize_filename(title or "", max_len=50)
    if not base or base == "untitled":
        host = urlparse(url).netloc
        base = sanitize_filename(host or "page", max_len=40)
    return f"{base}_{stamp}.txt"


def save_text(directory: Path, text: str, title: str = "", url: str = "") -> Path:
    """写入文本，UTF-8 带 BOM 以便 Windows 记事本正确识别中文。

    文件名用「标题 + 时间戳」，同秒内重复保存时追加序号，绝不覆盖已有文件。
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = _unique_path(directory, text_filename(title, url)[:-4], ".txt")
    # utf-8-sig 让 Windows 端打开不乱码；macOS/Linux 读取时自动忽略 BOM
    path.write_text(text, encoding="utf-8-sig")
    return path


def _unique_path(directory: Path, stem: str, ext: str) -> Path:
    """重名时追加序号，绝不覆盖已有文件。"""
    candidate = directory / f"{stem}{ext}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}{ext}"
        counter += 1
    return candidate


def save_images(
    directory: Path,
    urls: list[str],
    on_progress: "callable | None" = None,
) -> SaveReport:
    """逐张下载保存，真实统计成败。

    on_progress(done, total) 用于界面刷新进度，可为 None。
    """
    report = SaveReport()
    directory.mkdir(parents=True, exist_ok=True)
    total = len(urls)

    for index, url in enumerate(urls, start=1):
        data = fetch_image_bytes(url)
        if data is None:
            report.failed += 1
            report.errors.append(f"{url} -> download failed")
        else:
            try:
                ext = guess_extension(url, data)
                stem = sanitize_filename(f"image_{index:03d}")
                path = _unique_path(directory, stem, ext)
                path.write_bytes(data)
                report.ok += 1
                report.paths.append(path)
            except OSError as exc:
                report.failed += 1
                report.errors.append(f"{url} -> {exc}")

        if on_progress is not None:
            try:
                on_progress(index, total)
            except Exception:
                pass

    return report
