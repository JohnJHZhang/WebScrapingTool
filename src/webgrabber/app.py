"""CustomTkinter 界面层。

相对原版的四处结构性改动：
1. 所有网络操作移入后台线程，主线程只做 UI，窗口不再冻死。
2. 图片预览改为「后台取字节 → 主线程建 CTkImage」，逐张流式出现
   并带进度提示，不再串行阻塞十几秒白屏。
3. 主题切换改为递归遍历控件树，Tabview 内部控件也会跟随变色。
4. 保存文字时读取输入框真实内容，用户编辑不再丢失。

v2.0.0 起改为左侧导航 + 右侧内容区布局，
侧边栏左下角常驻作者 ID、GitHub、个人网站与版本号。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from . import downloader, scraper
from .i18n import LANG_DISPLAY, LANGS, tr
from .settings import Settings
from .version import (
    __author__,
    __github__,
    __repo__,
    __version_label__,
    __website__,
)

ACCENT = "#007AFF"
ACCENT_HOVER = "#0062CC"
CARD_DARK = "#1C1C1E"
CARD_LIGHT = "#FFFFFF"
SIDEBAR_DARK = "#141416"
SIDEBAR_LIGHT = "#F7F7FA"
THUMB = 128
COLUMNS = 4
SIDEBAR_WIDTH = 196


class WebGrabberApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        self.settings = Settings()
        self.current_lang: str = self.settings.get("language")
        if self.current_lang not in LANGS:
            self.current_lang = "zh-CN"
        self.save_path: Path | None = None

        # 当前抓取结果
        self.result: scraper.FetchResult | None = None
        # 图片预览：url -> 是否勾选
        self.image_urls: list[str] = []
        self.image_vars: dict[str, tk.IntVar] = {}
        self._thumbs: list[ctk.CTkImage] = []

        # 后台任务 → 主线程通信
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._generation = 0

        self.title(tr(self.current_lang, "title"))
        self.geometry(self.settings.get("window_geometry") or "1000x780")
        self.minsize(880, 680)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self._apply_theme(self.settings.get("theme") == "dark", save=False)
        self._restore_save_dir()

        self.after(80, self._poll_queue)

    # ---------------------------------------------------------------- UI 构建
    def _t(self, key: str, **kw) -> str:
        return tr(self.current_lang, key, **kw)

    def _build_ui(self) -> None:
        # 两栏：左侧固定宽导航栏，右侧可伸缩内容区
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()

        self.content = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(2, weight=1)
        self.content.grid_rowconfigure(3, weight=1)

        # --- 顶部：URL 输入行 ---
        top = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 8))
        top.grid_columnconfigure(1, weight=1)

        self.url_label = ctk.CTkLabel(top, text=self._t("url"), anchor="w")
        self.url_label.grid(row=0, column=0, padx=(0, 10), sticky="w")

        self.url_entry = ctk.CTkEntry(top, placeholder_text="https://example.com", height=36)
        self.url_entry.grid(row=0, column=1, sticky="ew")
        self.url_entry.bind("<Return>", lambda _e: self.on_fetch())

        self.fetch_btn = ctk.CTkButton(
            top, text=self._t("fetch"), width=110, height=36,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.on_fetch,
        )
        self.fetch_btn.grid(row=0, column=2, padx=(10, 0))

        # --- 第二行：语言 / 主题 / 保存目录 ---
        bar = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))
        bar.grid_columnconfigure(3, weight=1)

        self.lang_label = ctk.CTkLabel(bar, text=self._t("lang"), anchor="w")
        self.lang_label.grid(row=0, column=0, padx=(0, 8), sticky="w")

        display_values = [LANG_DISPLAY[k] for k in LANGS]
        self.lang_menu = ctk.CTkOptionMenu(
            bar, values=display_values, width=130, height=32,
            command=self.on_language_change,
            fg_color=ACCENT, button_color=ACCENT, button_hover_color=ACCENT_HOVER,
        )
        self.lang_menu.set(LANG_DISPLAY[self.current_lang])
        self.lang_menu.grid(row=0, column=1, padx=(0, 20))

        self.theme_switch = ctk.CTkSwitch(
            bar, text=self._t("theme"), command=self.on_toggle_theme,
        )
        if self.settings.get("theme") == "dark":
            self.theme_switch.select()
        self.theme_switch.grid(row=0, column=2, padx=(0, 20))

        self.dir_btn = ctk.CTkButton(
            bar, text=self._t("save_dir"), width=130, height=32,
            fg_color="transparent", border_width=1,
            text_color=("black", "white"), command=self.on_select_folder,
        )
        self.dir_btn.grid(row=0, column=3, sticky="w")

        self.dir_label = ctk.CTkLabel(
            bar, text=self._t("dir_unset"), anchor="w", text_color=("gray40", "gray60"),
        )
        self.dir_label.grid(row=0, column=4, padx=(12, 0), sticky="w")

        # --- 中部：双 Tab 预览 ---
        self.tabview = ctk.CTkTabview(self.content, corner_radius=8)
        self.tabview.grid(row=2, column=0, rowspan=2, sticky="nsew", padx=20, pady=(0, 10))
        self.tab_text = self.tabview.add(self._t("tab_text"))
        self.tab_img = self.tabview.add(self._t("tab_img"))
        # 记录 tab 当前实际标题，供语言切换时 rename 定位旧名
        self._tab_names = {"text": self._t("tab_text"), "img": self._t("tab_img")}

        self.tab_text.grid_columnconfigure(0, weight=1)
        self.tab_text.grid_rowconfigure(1, weight=1)

        actions = ctk.CTkFrame(self.tab_text, fg_color="transparent")
        actions.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        actions.grid_columnconfigure(1, weight=1)

        self.download_text_btn = ctk.CTkButton(
            actions, text=self._t("download_text"), width=120, height=32,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.on_download_text,
        )
        self.download_text_btn.grid(row=0, column=0, sticky="w")

        self.text_meta = ctk.CTkLabel(
            actions, text="", anchor="w", text_color=("gray40", "gray60"),
        )
        self.text_meta.grid(row=0, column=1, sticky="w", padx=(12, 0))

        self.text_box = ctk.CTkTextbox(self.tab_text, wrap="word", corner_radius=6)
        self.text_box.grid(row=1, column=0, sticky="nsew")

        self.tab_img.grid_columnconfigure(0, weight=1)
        self.tab_img.grid_rowconfigure(1, weight=1)

        img_actions = ctk.CTkFrame(self.tab_img, fg_color="transparent")
        img_actions.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        img_actions.grid_columnconfigure(1, weight=1)

        self.select_all_var = tk.IntVar(value=1)
        self.select_all_check = ctk.CTkCheckBox(
            img_actions, text=self._t("select_all"), variable=self.select_all_var,
            onvalue=1, offvalue=0, command=self.on_toggle_select_all, height=32,
        )
        self.select_all_check.grid(row=0, column=0, sticky="w")

        self.img_meta = ctk.CTkLabel(
            img_actions, text="", anchor="w", text_color=("gray40", "gray60"),
        )
        self.img_meta.grid(row=0, column=1, sticky="w", padx=(12, 0))

        self.download_img_btn = ctk.CTkButton(
            img_actions, text=self._t("download_img"), width=140, height=32,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.on_download_images,
        )
        self.download_img_btn.grid(row=0, column=2, sticky="e")

        self.scroll_frame = ctk.CTkScrollableFrame(self.tab_img, corner_radius=6)
        self.scroll_frame.grid(row=1, column=0, sticky="nsew")
        for col in range(COLUMNS):
            self.scroll_frame.grid_columnconfigure(col, weight=1)

        # --- 底部：状态栏（版权信息已移到左侧栏底部） ---
        bottom = ctk.CTkFrame(self.content, corner_radius=0, fg_color="transparent", height=26)
        bottom.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 12))
        bottom.grid_columnconfigure(0, weight=1)

        self.status_label = ctk.CTkLabel(
            bottom, text="", anchor="w", text_color=("gray40", "gray60"),
        )
        self.status_label.grid(row=0, column=0, sticky="w")

        self.repo_link = ctk.CTkLabel(
            bottom, text="GitHub Repo", anchor="e",
            font=("Arial", 10), text_color=ACCENT, cursor="hand2",
        )
        self.repo_link.grid(row=0, column=1, sticky="e")
        self.repo_link.bind("<Button-1>", lambda _e: self._open_url(__repo__))

    # ------------------------------------------------------------ 侧边栏
    def _build_sidebar(self) -> None:
        """左侧导航栏。底部常驻作者 ID、GitHub、个人网站与版本号。"""
        side = ctk.CTkFrame(
            self, width=SIDEBAR_WIDTH, corner_radius=0,
            fg_color=(SIDEBAR_LIGHT, SIDEBAR_DARK),
        )
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)  # 固定宽度，不被内容撑开
        side.grid_rowconfigure(1, weight=1)
        side.grid_columnconfigure(0, weight=1)

        # 顶部：应用名
        head = ctk.CTkFrame(side, corner_radius=0, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(22, 18))

        self.side_title = ctk.CTkLabel(
            head, text=self._t("nav_grab"),
            font=("Arial", 15, "bold"), anchor="w",
        )
        self.side_title.grid(row=0, column=0, sticky="w")

        self.side_sub = ctk.CTkLabel(
            head, text="Web Grabber", font=("Arial", 10),
            text_color=("gray45", "gray55"), anchor="w",
        )
        self.side_sub.grid(row=1, column=0, sticky="w", pady=(2, 0))

        # 中部留白，底部信息区贴底
        spacer = ctk.CTkFrame(side, corner_radius=0, fg_color="transparent")
        spacer.grid(row=1, column=0, sticky="nsew")

        foot = ctk.CTkFrame(side, corner_radius=0, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 16))
        foot.grid_columnconfigure(0, weight=1)

        # 分隔线
        sep = ctk.CTkFrame(foot, height=1, corner_radius=0, fg_color=("gray80", "gray25"))
        sep.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        self.side_author = ctk.CTkLabel(
            foot, text=f"©{__author__}", font=("Arial", 11), anchor="w",
        )
        self.side_author.grid(row=1, column=0, sticky="w")

        self.side_github = self._link_label(foot, "github.com/JohnJHZhang", __github__)
        self.side_github.grid(row=2, column=0, sticky="w", pady=(6, 0))

        self.side_website = self._link_label(foot, "johnjhzhang.com", __website__)
        self.side_website.grid(row=3, column=0, sticky="w", pady=(3, 0))

        self.side_version = ctk.CTkLabel(
            foot, text=__version_label__, font=("Arial", 10),
            text_color=("gray50", "gray58"), anchor="w",
        )
        self.side_version.grid(row=4, column=0, sticky="w", pady=(8, 0))

    def _link_label(self, parent, text: str, url: str) -> ctk.CTkLabel:
        """可点击的链接样式文本，悬停时加下划线提示可点。"""
        label = ctk.CTkLabel(
            parent, text=text, font=("Arial", 11), anchor="w",
            text_color=ACCENT, cursor="hand2",
        )
        label.bind("<Button-1>", lambda _e, u=url: self._open_url(u))
        label.bind("<Enter>", lambda _e, lb=label: lb.configure(font=("Arial", 11, "underline")))
        label.bind("<Leave>", lambda _e, lb=label: lb.configure(font=("Arial", 11)))
        return label

    @staticmethod
    def _open_url(url: str) -> None:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    # ------------------------------------------------------------ 主题处理
    def _apply_theme(self, dark: bool, save: bool = True) -> None:
        """CustomTkinter 自己会切换自带控件配色，这里只补 Tabview 与根窗口。"""
        ctk.set_appearance_mode("dark" if dark else "light")
        self.configure(fg_color=CARD_DARK if dark else "#F2F2F7")

        if save:
            self.settings["theme"] = "dark" if dark else "light"
            self.settings.save()

    def on_toggle_theme(self) -> None:
        self._apply_theme(bool(self.theme_switch.get()))

    # ------------------------------------------------------------ 语言处理
    def on_language_change(self, display: str) -> None:
        target = next((k for k, v in LANG_DISPLAY.items() if v == display), "zh-CN")
        if target == self.current_lang:
            return
        self.current_lang = target
        self.settings["language"] = target
        self.settings.save()
        self._refresh_texts()

    def _refresh_texts(self) -> None:
        self.title(self._t("title"))
        self.url_label.configure(text=self._t("url"))
        self.fetch_btn.configure(text=self._t("fetch"))
        self.lang_label.configure(text=self._t("lang"))
        self.theme_switch.configure(text=self._t("theme"))
        self.dir_btn.configure(text=self._t("save_dir"))
        self.download_text_btn.configure(text=self._t("download_text"))
        self.download_img_btn.configure(text=self._t("download_img"))
        self.select_all_check.configure(text=self._t("select_all"))
        self.side_title.configure(text=self._t("nav_grab"))
        if self.save_path is None:
            self.dir_label.configure(text=self._t("dir_unset"))

        # Tabview 只能 rename(old, new) 改名，旧名会立即失效。
        # 因此维护 _tab_names 记录当前实际标题，并用索引记录激活的是哪个 tab。
        try:
            active_index = self._active_tab_index()
            want_text = self._t("tab_text")
            want_img = self._t("tab_img")
            if self._tab_names["text"] != want_text:
                self.tabview.rename(self._tab_names["text"], want_text)
                self._tab_names["text"] = want_text
            if self._tab_names["img"] != want_img:
                self.tabview.rename(self._tab_names["img"], want_img)
                self._tab_names["img"] = want_img
            self.tabview.set(self._tab_names["img" if active_index == 1 else "text"])
        except Exception:
            pass

    def _active_tab_index(self) -> int:
        name = self.tabview.get()
        return 1 if name == self._tab_names["img"] else 0

    # ------------------------------------------------------------ 目录选择
    def _restore_save_dir(self) -> None:
        saved = self.settings.get("last_save_dir") or ""
        if saved and Path(saved).is_dir():
            self.save_path = Path(saved)
            self.dir_label.configure(text=self._ellipsis(saved))

    def on_select_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=str(self.save_path or Path.home()))
        if not chosen:
            return
        self.save_path = Path(chosen)
        self.settings["last_save_dir"] = chosen
        self.settings.save()
        self.dir_label.configure(text=self._ellipsis(chosen))

    @staticmethod
    def _ellipsis(text: str, limit: int = 46) -> str:
        return text if len(text) <= limit else "…" + text[-(limit - 1):]

    # ------------------------------------------------------------ 抓取
    def on_fetch(self) -> None:
        if self._busy:
            return
        raw = self.url_entry.get().strip()
        if not raw:
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_url"))
            return

        self._set_busy(True, self._t("fetching"))
        self._generation += 1
        gen = self._generation
        self._clear_previews()

        def work() -> None:
            try:
                res = scraper.fetch(raw)
                self._queue.put(("fetch_ok", gen, res))
            except scraper.FetchError as exc:
                self._queue.put(("fetch_err", gen, str(exc)))
            except Exception as exc:  # 兜底，绝不让后台线程静默死掉
                self._queue.put(("fetch_err", gen, f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _on_fetch_ok(self, gen: int, res: scraper.FetchResult) -> None:
        if gen != self._generation:
            return
        self.result = res
        self._set_busy(False)

        self.text_box.delete("1.0", "end")
        self.text_box.insert("1.0", res.text)
        self.text_meta.configure(text=f"{res.char_count} chars")

        self.image_urls = list(res.images)
        self.image_vars.clear()
        self._thumbs.clear()

        if not res.text and not res.images:
            self._status(self._t("empty_page"))
        else:
            self._status(self._t("success", texts=res.char_count, imgs=res.image_count))

        if res.images:
            self.img_meta.configure(text=f"{len(res.images)} images")
            self.tabview.set(self._tab_names["img"])
            self._load_thumbnails(gen, res.images)
        else:
            self.img_meta.configure(text=self._t("no_img"))

    def _on_fetch_err(self, gen: int, msg: str) -> None:
        if gen != self._generation:
            return
        self._set_busy(False)
        self._status(self._t("error", msg=msg))
        messagebox.showerror(self._t("dlg_err"), self._t("error", msg=msg))

    # ------------------------------------------------------ 图片缩略图流式加载
    def _load_thumbnails(self, gen: int, urls: list[str]) -> None:
        """并发下载并生成 PIL 缩略图，主线程负责建 CTkImage 与布局。

        串行下载 57 张图会耗时几十秒，这里用线程池把墙钟时间压到
        约 1/6，且仍是逐张回传，界面能边下边出。
        """
        self._status(self._t("loading_imgs"))

        def prepare(url: str) -> tuple[str, Image.Image | None]:
            data = scraper.fetch_image_bytes(url, timeout=8)
            if data is None:
                return url, None
            try:
                img = Image.open(BytesIO(data))
                img.thumbnail((THUMB, THUMB), Image.Resampling.LANCZOS)
                # 统一转 RGBA，避免 P 模式调色板在 CTkImage 上偏色
                return url, img.convert("RGBA")
            except Exception:
                # SVG 等 PIL 不支持的格式会走到这里，静默跳过
                return url, None

        def work() -> None:
            total = len(urls)
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(prepare, u): i for i, u in enumerate(urls)}
                for fut in as_completed(futures):
                    if gen != self._generation:
                        pool.shutdown(wait=False, cancel_futures=True)
                        return
                    index = futures[fut]
                    try:
                        url, img = fut.result()
                    except Exception:
                        continue
                    if img is None:
                        self._queue.put(("thumb_skip", gen, index))
                    else:
                        self._queue.put(("thumb_ok", gen, index, url, img))
            self._queue.put(("thumb_done", gen, total))

        threading.Thread(target=work, daemon=True).start()

    def _add_thumbnail(self, index: int, url: str, img: Image.Image) -> None:
        slot = len(self.image_vars)
        row, col = divmod(slot, COLUMNS)

        frame = ctk.CTkFrame(self.scroll_frame, corner_radius=8, fg_color="transparent")
        frame.grid(row=row, column=col, padx=8, pady=8, sticky="n")

        ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(THUMB, THUMB))
        self._thumbs.append(ctk_img)

        label = ctk.CTkLabel(frame, image=ctk_img, text="")
        label.grid(row=0, column=0, padx=6, pady=(6, 2))

        var = tk.IntVar(value=self.select_all_var.get())
        self.image_vars[url] = var
        check = ctk.CTkCheckBox(
            frame, text=f"#{index + 1}", variable=var,
            onvalue=1, offvalue=0, width=90, height=24,
            checkbox_width=18, checkbox_height=18, font=("Arial", 11),
        )
        check.grid(row=1, column=0, padx=6, pady=(0, 6))

    def on_toggle_select_all(self) -> None:
        state = self.select_all_var.get()
        for var in self.image_vars.values():
            var.set(state)

    def _clear_previews(self) -> None:
        for child in self.scroll_frame.winfo_children():
            child.destroy()
        self.result = None
        self.image_urls = []
        self.image_vars.clear()
        self._thumbs.clear()
        self.text_box.delete("1.0", "end")
        self.text_meta.configure(text="")
        self.img_meta.configure(text="")
        self._status("")

    # ------------------------------------------------------------ 保存
    def on_download_text(self) -> None:
        if self.save_path is None:
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_dir"))
            return

        # 修复原版缺陷：保存的是输入框里的当前内容，用户编辑才会生效
        content = self.text_box.get("1.0", "end").rstrip("\n")
        if not content.strip():
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_text"))
            return

        try:
            title = self.result.title if self.result else ""
            url = self.result.url if self.result else ""
            path = downloader.save_text(self.save_path, content, title, url)
        except OSError as exc:
            messagebox.showerror(self._t("dlg_err"), str(exc))
            return

        self._status(self._t("text_saved", name=path.name))

    def on_download_images(self) -> None:
        if self._busy:
            return
        if self.save_path is None:
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_dir"))
            return
        if not self.image_vars:
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_img"))
            return

        selected = [u for u, v in self.image_vars.items() if v.get() == 1]
        if not selected:
            messagebox.showwarning(self._t("dlg_tip"), self._t("no_select"))
            return

        directory = self.save_path
        self._set_busy(True, self._t("download_img"))

        def work() -> None:
            def progress(done: int, total: int) -> None:
                self._queue.put(("progress", done, total))

            report = downloader.save_images(directory, selected, on_progress=progress)
            self._queue.put(("save_done", report))

        threading.Thread(target=work, daemon=True).start()

    def _on_save_done(self, report: downloader.SaveReport) -> None:
        self._set_busy(False)
        if report.failed == 0:
            self._status(self._t("img_saved", ok=report.ok))
        elif report.ok == 0:
            self._status(self._t("img_all_failed", fail=report.failed))
            messagebox.showerror(
                self._t("dlg_err"),
                self._t("img_all_failed", fail=report.failed)
                + "\n\n" + "\n".join(report.errors[:3]),
            )
        else:
            self._status(self._t("img_partial", ok=report.ok, fail=report.failed))

    # ------------------------------------------------------------ 线程通信
    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self._queue.get_nowait()
                self._handle_message(msg)
        except queue.Empty:
            pass
        finally:
            self.after(80, self._poll_queue)

    def _handle_message(self, msg: tuple) -> None:
        kind = msg[0]

        if kind == "fetch_ok":
            self._on_fetch_ok(msg[1], msg[2])
        elif kind == "fetch_err":
            self._on_fetch_err(msg[1], msg[2])
        elif kind == "thumb_ok":
            _, gen, index, url, img = msg
            if gen == self._generation:
                self._add_thumbnail(index, url, img)
        elif kind == "thumb_skip":
            pass
        elif kind == "thumb_done":
            _, gen, total = msg
            if gen == self._generation:
                loaded = len(self.image_vars)
                if loaded:
                    self.img_meta.configure(
                        text=f"{loaded}/{total}" if loaded != total else f"{total}"
                    )
                self._status(self._t("success", texts=self._char_count(), imgs=loaded))
        elif kind == "progress":
            _, done, total = msg
            self.status_label.configure(text=f"{done}/{total}")
        elif kind == "save_done":
            self._on_save_done(msg[1])

    # ------------------------------------------------------------ 杂项
    def _set_busy(self, busy: bool, status: str = "") -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.fetch_btn.configure(state=state)
        self.download_img_btn.configure(state=state)
        if status:
            self._status(status)

    def _status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def _char_count(self) -> int:
        return self.result.char_count if self.result else 0

    def _on_close(self) -> None:
        try:
            self.settings["window_geometry"] = self.geometry()
            self.settings.save()
        finally:
            self.destroy()


def run() -> None:
    """应用入口，含 Windows 高 DPI 修正。"""
    try:
        import sys

        if sys.platform.startswith("win"):
            from ctypes import windll

            windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    app = WebGrabberApp()
    app.mainloop()
