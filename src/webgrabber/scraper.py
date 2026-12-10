"""网页抓取与解析层，完全不依赖任何 GUI。

与原版相比的关键改进：
1. 完整的 User-Agent，原版是截断的残缺串，多数站点会直接 403。
2. 正文提取优先走 <article>/<main>，剔除 nav/footer/script 等噪声块。
3. 编码回退：先信任响应头，再试 apparent_encoding，最后 utf-8。
4. 图片 URL 去重、过滤非 http(s) 协议、限制总量。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

# 正文提取时要剔除的噪声容器
NOISE_TAGS = (
    "script", "style", "noscript", "nav", "footer", "header", "aside",
    "form", "iframe", "svg", "button", "template",
)

# 正文候选容器，按优先级排列
CONTENT_SELECTORS = ("article", "main", "[role=main]", "#content", ".content", ".post", ".article")

MAX_IMAGES = 200
REQUEST_TIMEOUT = 15


class FetchError(Exception):
    """抓取失败，message 直接用于界面提示。"""


@dataclass
class FetchResult:
    url: str
    title: str
    text: str
    images: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return len(re.sub(r"\s+", "", self.text))

    @property
    def image_count(self) -> int:
        return len(self.images)


def normalize_url(raw: str) -> str:
    """补全协议、去掉首尾空白。用户只输 example.com 也能用。"""
    url = (raw or "").strip()
    if not url:
        raise FetchError("empty url")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError(f"unsupported scheme: {parsed.scheme}")
    if not parsed.netloc:
        raise FetchError("invalid url")
    return url


def _decode(response: requests.Response) -> str:
    """按响应头 → apparent_encoding → utf-8 的顺序确定编码。

    requests 在缺少 charset 的响应上会默认 iso-8859-1，中文站点会全乱码，
    这里绕过 .text 自己解。
    """
    raw = response.content
    header_charset = None
    ctype = response.headers.get("Content-Type", "")
    m = re.search(r"charset=([\w\-]+)", ctype, re.I)
    if m:
        header_charset = m.group(1).strip().lower()

    candidates: list[str] = []
    if header_charset and header_charset not in ("iso-8859-1", "latin-1"):
        candidates.append(header_charset)
    apparent = getattr(response, "apparent_encoding", None)
    if apparent:
        candidates.append(apparent.lower())
    candidates.extend(["utf-8", "gb18030", "big5"])

    seen = set()
    for enc in candidates:
        if enc in seen:
            continue
        seen.add(enc)
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_text(soup: BeautifulSoup) -> str:
    """先剔除噪声节点，再优先从正文容器取文本，最后回退整页。"""
    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()

    root = None
    for selector in CONTENT_SELECTORS:
        try:
            found = soup.select_one(selector)
        except Exception:
            found = None
        if found is not None:
            root = found
            break

    target = root if root is not None else soup

    text = target.get_text(separator="\n", strip=True)
    # 压缩连续空行，去掉单字符行（多为导航残留）
    lines = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if len(stripped) < 2 and not stripped.isalnum():
            continue
        lines.append(stripped)
    return "\n".join(lines)


def _extract_images(soup: BeautifulSoup, base_url: str) -> list[str]:
    """收集图片地址：去重、过滤协议、补全相对路径。"""
    seen: set[str] = set()
    images: list[str] = []

    for img in soup.find_all("img"):
        # 优先真实的懒加载属性，有站点把真图放在 data-src
        src = (
            img.get("src")
            or img.get("data-src")
            or img.get("data-original")
            or ""
        )
        src = str(src).strip()
        if not src or src.startswith("data:image/"):
            continue

        full = urljoin(base_url, src)
        parsed = urlparse(full)
        if parsed.scheme not in ("http", "https"):
            continue
        if full in seen:
            continue

        seen.add(full)
        images.append(full)
        if len(images) >= MAX_IMAGES:
            break

    return images


def _extract_title(soup: BeautifulSoup, url: str) -> str:
    if soup.title and soup.title.string:
        return soup.title.string.strip()
    h1 = soup.find("h1")
    if h1:
        return h1.get_text(strip=True)
    return urlparse(url).netloc


def fetch(url: str, timeout: int = REQUEST_TIMEOUT) -> FetchResult:
    """抓取并解析一个页面。所有网络异常统一包成 FetchError。"""
    target = normalize_url(url)

    try:
        response = requests.get(
            target,
            headers=DEFAULT_HEADERS,
            timeout=timeout,
            verify=True,
            allow_redirects=True,
        )
        response.raise_for_status()
    except requests.exceptions.SSLError as exc:
        raise FetchError(f"SSL certificate error: {exc}") from exc
    except requests.exceptions.Timeout as exc:
        raise FetchError(f"request timed out after {timeout}s") from exc
    except requests.exceptions.ConnectionError as exc:
        raise FetchError("connection failed, check the URL or network") from exc
    except requests.exceptions.HTTPError as exc:
        status = getattr(exc.response, "status_code", "?")
        raise FetchError(f"HTTP {status}") from exc
    except requests.exceptions.RequestException as exc:
        raise FetchError(str(exc)) from exc

    html = _decode(response)
    soup = BeautifulSoup(html, "html.parser")

    final_url = response.url or target
    title = _extract_title(soup, final_url)

    # 顺序很重要：图片必须在正文清洗之前提取。
    # _extract_text 会 decompose 掉 nav/header/footer 等噪声容器，
    # 而这些容器里往往有 logo、图标等有效图片，先提图再清正文才不会漏。
    images = _extract_images(soup, final_url)
    text = _extract_text(soup)

    return FetchResult(url=final_url, title=title, text=text, images=images)


def fetch_image_bytes(url: str, timeout: int = 10) -> bytes | None:
    """下载单张图片的原始字节，失败返回 None（供预览与保存复用）。"""
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout, verify=True)
        resp.raise_for_status()
        if not resp.content:
            return None
        return resp.content
    except requests.exceptions.RequestException:
        return None
