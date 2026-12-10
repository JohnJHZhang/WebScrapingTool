# Changelog

## 2.0.0 — 2026-12-10

界面重构 + 架构分层版本。新增左侧导航栏与常驻作者信息区，修复 v1.0.1 的全部已知缺陷。

### 新增

- **左侧导航栏布局**：左下角常驻显示作者 ID `©JohnJHZhang`、GitHub 主页
  `github.com/JohnJHZhang`、个人网站 `johnjhzhang.com` 与当前版本号，
  三个链接均可点击直接跳转浏览器
- 项目五层分层架构：`scraper` / `downloader` / `i18n` / `settings` / `app`
  —— 业务逻辑与界面完全解耦，可脱离 GUI 独立测试
- 配置持久化到系统标准目录（macOS `~/Library/Application Support/WebGrabber`，
  Windows `%APPDATA%\WebGrabber`），记忆语言、主题、保存目录、窗口尺寸
- 正文智能提取：优先 `article` / `main` 等容器，剔除 12 类噪声标签
- 图片缩略图 8 线程并发加载，57 张图实测 11.2s → 2.7s
- 弹窗提示全量 i18n，五语言各 34 个键
- 输入网址自动补全协议，输入 `example.com` 即可抓取

### 修复

- 抓取含图页面时主线程阻塞十几秒至数分钟，窗口完全无响应
- `a.jpg?w=800` 类 URL 生成非法文件名，图片静默丢失却提示全部成功
- 图片扩展名按「魔数 → URL 路径 → MIME」三级判定，纠正错误后缀
- 保存文字时忽略用户在预览框中的编辑
- 文字文件固定命名 `网页文字.txt`，抓多页时互相覆盖
- 文字同名保存改为追加序号，同秒内连续保存也不覆盖
- 切换语言后弹窗标题与正文仍为中文
- User-Agent 为截断残串，多数站点直接返回 403
- 正文 `get_text()` 全量提取，导航栏与页脚混入
- 主题切换时 Tabview 内部控件不跟随变色
- 打包无谓包含 numpy / setuptools 等未使用依赖
- `CFBundleIdentifier` 使用中文、版本号 `0.0.0` 与代码 `v1.0.1` 不一致

### 变更

- 版本号由 `v1.0.1 Beta` 提升至 `v2.0.0`
- 版权信息从窗口底部状态栏移至左侧导航栏底部
- 应用标识改为 `com.johnjhzhang.webgrabber`

### 已知限制

- 仅支持服务端渲染页面，SPA 站点需无头浏览器方案
- SVG 图片可保存但不生成位图缩略图（Pillow 不支持）
- macOS 产物为 ad-hoc 签名，外部分发首次打开需右键「打开」放行

---

## 1.0.1 — 2026-11-10

原始版本（`WebGrabber.py` 单文件，407 行）。
基于 Python + CustomTkinter，实现网页文字提取、图片批量下载、五语言界面、明暗双主题。
