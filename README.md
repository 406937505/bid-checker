# 宁波联通标书本地离线查重系统

> 纯本地离线桌面版 + 核心查重引擎 · Word/PDF 跨格式查重 · 证书 OCR 编号比对 · 招标基准片段级排除

本仓库（`bid-checker`）为「宁波联通标书本地离线查重系统」**第三阶段（Windows 构建准备就绪版）**，纯本地离线运行，不联网、不上传文件，目标为 Windows 免安装免管理员权限单文件 `.exe`（通过 GitHub Actions `windows-latest` 自动测试与构建）。

核心能力一览：

- **PySide6 中文桌面端**（独立模块 `bid_checker/gui/`，核心引擎完全解耦；2 份自动双份核对，3 份及以上自动矩阵 + 三方共同重复；独立招标基准导入位支持片段级文字与单图排除，整段排除需满足 **≥70% 覆盖率门槛** 防误吞）；
- **全文一致性（含招标原文）独立指标与高度雷同告警**（v1.0.0 内置：在招标排除之前采用字符 5-gram 多重集 Dice 计算两两全文一致性，与「剔除招标原文后的文字重复率」严格分开展示；当任一对全文一致性 ≥95% 时在界面、Markdown/HTML 报告与 CLI 中触发红色醒目警告，并在总览清晰披露每份文件的**全文段落数 / 参与查重段落数 / 招标已排除段落数**）；
- **内置离线证书 OCR**（`rapidocr-onnxruntime`，PP-OCRv4 ONNX 模型随程序打包分发，自动提取证书编号、获证单位、有效期并跨文件高风险匹配；不可用时显式降级，绝不伪造）；
- **持久化用户白名单（隐私优先）**（标记忽略的段落/图片自动落盘至用户目录 `~/.bid-checker/whitelist.json`，软件重启后自动加载生效；**仅存 SHA-256 / pHash 哈希指纹与必要短标识，不存标书正文**；界面可单条恢复或一键清除全部持久化白名单）；
- **离线 HTML / Markdown / JSON 报告导出**（HTML 含 Base64 图片缩略图并排、点击查看大图、公共片段高亮与默认折叠的招标排除审计清单）；
- **Windows 单文件构建流水线**（`bid-checker.spec` + `.github/workflows/build-windows.yml`，在 `windows-latest` Python 3.12 上先跑全量测试，再打包无控制台黑框的单文件 `LT-BidChecker1.0.exe` 并上传 Artifact）。

---

## 一、目录结构（拟入库代码与文本文件）

```text
bid-checker/
├── .github/workflows/
│   └── build-windows.yml          # GitHub Actions Windows 自动测试与 .exe 构建流水线
├── .gitignore                     # 忽略 .venv、构建产物、本地报告、截图、日志与样本二进制
├── bid-checker.spec               # PyInstaller 跨平台打包配置（单文件、无控制台、含 OCR 模型）
├── bid_checker_app.py             # GUI 独立启动入口（供 PyInstaller 与直接启动调用）
├── requirements.txt               # 运行期依赖（已改用 PySide6-Essentials 精简体积）
├── requirements-build.txt         # 构建期依赖（-r requirements.txt + PyInstaller）
├── README.md                      # 本文档：构建、Windows 使用、白名单、依赖裁剪与已知限制
├── PUSH_MANIFEST.md               # 拟推送文件清单与敏感信息自查结果
├── 需求与原型任务书.md             # 原始需求与各阶段任务书
├── bid_checker/                   # 核心查重引擎 + 独立桌面界面包
│   ├── __init__.py
│   ├── _version.py                # 统一版本号（供界面与 CI Artifact 命名读取）
│   ├── __main__.py                # 命令行入口：python -m bid_checker
│   ├── config.py                  # 可配置阈值与忽略规则
│   ├── models.py                  # 报告与中间结果数据结构（引擎与 UI 共用）
│   ├── extractors.py              # .docx / .pdf 解析、定位、图片抽取、扫描件与损坏文件提示
│   ├── text_matcher.py            # 文本规范化、忽略过滤、段落级完全/近似重复与高亮
│   ├── image_matcher.py           # 四级图片查重（SHA-256 -> pHash/dHash+NCC -> SIFT+RANSAC -> OCR 编号）
│   ├── tender_excluder.py         # 招标基准文件独立解析、片段级文字排除与单图排除
│   ├── ocr.py                     # 离线 OCR：RapidOCRBackend（兼容 _MEIPASS）-> Tesseract -> 显式降级
│   ├── metadata_analyzer.py       # 文档痕迹对比（作者、最后修改人、创建时间、模板等）
│   ├── whitelist.py               # 跨平台用户白名单持久化（Path.home()/.bid-checker/whitelist.json）
│   ├── engine.py                  # 主编排引擎 + 白名单即时重算 filter_report_with_whitelist
│   ├── reporter.py                # Markdown / 离线单文件 HTML（含缩略图）/ JSON 报告导出
│   ├── cli.py                     # 命令行入口（支持 --tender、-o、--html-out、--json-out）
│   └── gui/                       # 独立 PySide6 中文桌面界面模块
│       ├── __init__.py
│       ├── __main__.py            # 桌面界面入口：python -m bid_checker.gui
│       ├── styles.py              # 跨平台中文字体探测与 QSS 样式
│       ├── worker.py              # 后台 QThread 查重线程（带进度信号，不假死）
│       ├── widgets.py             # 拖拽导入区、折叠审计面板、大图查看器、白名单管理对话框
│       └── main_window.py         # 主窗口（概览与热力矩阵、高亮文字对照、缩略图并排、痕迹、审计）
├── scripts/
│   ├── generate_samples.py        # 可重复生成 3 份混合格式测试标书、1 份招标基准与埋入清单
│   └── capture_gui_screenshot.py  # 在 QT_QPA_PLATFORM=offscreen 下跑通样本并抓取界面预览图
├── samples/
│   └── 埋入清单.md                 # 测试样本埋入项（P1–P7、T1–T3）说明（二进制样本按需生成，不入库）
└── tests/
    ├── test_bid_checker.py                # 原 11 项核心与招标排除回归测试
    ├── test_ocr_rapidocr.py               # 5 项真实 RapidOCR 证书编号识别/匹配/降级测试
    ├── test_gui_smoke.py                  # 3 项 PySide6 无头（offscreen）冒烟与功能测试
    ├── test_whitelist_persistence.py      # 5 项白名单持久化、隐私边界与损坏容错测试
    └── test_tender_exclusion_regression.py # 6 项招标覆盖率门槛、全文一致性与段落计数回归测试
```

---

## 二、GitHub Actions 构建 Windows 版说明

项目已配置 `.github/workflows/build-windows.yml`，在 GitHub 托管的 `windows-latest`（Python 3.12）环境中全自动完成测试与免安装 `.exe` 打包，无需本地 Windows 机器。

### 1. 触发方式

- **自动触发**：将代码推送到 `main` 分支时自动触发；
- **手动触发（推荐发布前使用）**：
  1. 打开 GitHub 仓库页面，进入顶部 **Actions** 标签页；
  2. 在左侧工作流列表选择 **Build Windows Executable**；
  3. 点击右侧 **Run workflow** 按钮，选择分支（默认 `main`）并点击确认。

### 2. 构建流程与 CI 测试开关

工作流按以下顺序执行：

1. 检出仓库并配置 Python 3.12 + pip 依赖缓存（缓存键绑定 `requirements.txt` 与 `requirements-build.txt`）；
2. 安装运行期依赖与 PyInstaller（`pip install -r requirements-build.txt`）；
3. 读取 `bid_checker/_version.py` 版本号与 UTC 构建日期（`YYYYMMDD`）；
4. 设置 `QT_QPA_PLATFORM=offscreen` 与 `PYTHONUTF8=1`，运行全部自动化测试（`python -m unittest discover -s tests -v`）；
   - 如个别环境遇 CI 无头图形库或算力波动，可通过环境变量临时跳过而不删除测试：
     - `BID_CHECKER_SKIP_GUI_TESTS=1`（对应手动触发界面中的 `skip_gui_tests` 开关）
     - `BID_CHECKER_SKIP_OCR_TESTS=1`（对应手动触发界面中的 `skip_ocr_tests` 开关）
   - 默认值均为 `false`（全量运行，包括 GUI 无头测试与真实 RapidOCR 测试）。
5. 执行 `pyinstaller --clean --noconfirm bid-checker.spec` 打包单文件无黑框 `dist/LT-BidChecker1.0.exe`；
6. 校验产物存在且体积正常，输出文件大小与 SHA-256 校验和到工作流 Summary；
7. 使用 `actions/upload-artifact@v4` 上传构建产物，名称格式：`bid-checker-windows-v<版本号>-<YYYYMMDD>`（例如 `bid-checker-windows-v1.0.0-20261225`，默认保留 30 天）。

### 3. 下载产物

1. 进入已完成（绿色对勾）的 **Build Windows Executable** 运行记录；
2. 滚动至页面底部的 **Artifacts** 区域；
3. 点击 `bid-checker-windows-vX.Y.Z-YYYYMMDD` 下载压缩包；
4. 本地解压后即得免安装单文件 `LT-BidChecker1.0.exe`。

### 4. Windows 本地命令行手动构建（可选）

如果直接在 Windows 10/11 电脑（Python 3.12）本地构建，在项目根目录运行一条命令即可：

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-build.txt
.venv\Scripts\pyinstaller --clean --noconfirm bid-checker.spec
```

构建完成后产物位于 `dist\LT-BidChecker1.0.exe`。

---

## 三、Windows 免安装版使用说明

1. **双击即用，免安装免管理员权限**：
   - 将下载解压得到的 `LT-BidChecker1.0.exe` 放到任意本地文件夹，直接双击启动（无黑色命令行窗口）。
   - **关于首次运行提示**：由于 `.exe` 未购买商业代码签名证书，Windows Defender SmartScreen 首次可能弹出「Windows 已保护你的电脑」蓝色提示框；点击 **更多信息** → **仍要运行** 即可（也可先核对 GitHub Actions 页面公布的 SHA-256 校验值）。
   - **首次启动解包耗时**：单文件模式每次启动需将 Qt、OpenCV、ONNX Runtime 与 OCR 模型解压到系统临时目录，通常需等待 **3–8 秒**出现主窗口，属正常现象。
2. **纯本地离线，文件绝不上传**：
   - 全部文档解析、图像比对、PP-OCRv4 证书编号识别、HTML/Markdown 报告生成均在本机 CPU 离线完成；
   - 软件不发起任何网络请求，标书文件与查重报告不会离开本机，断网环境可完整使用。
3. **基本操作流程**：
   - 左侧蓝色区拖入或选择 **≥2 份参检投标文件**（支持 `.docx` 与文字版 `.pdf` 跨格式比对；2 份自动双份对照，3 份及以上自动矩阵 + 三方共同重复）；
   - 如需排除招标原文与招标附图，在左侧琥珀色区导入 **招标文件 / 答疑补遗**（可多份，不算投标方、不入两两矩阵）；
   - 点击 **开始离线查重**，完成后可逐页查看**全文一致性（含招标原文）**、**剔除招标后文字重复率**、每份文件的**全文段落数 / 参与查重段落数 / 招标已排除段落数**、文字高亮对照、图片缩略图并排（点击查看大图与 OCR 原文）、文档痕迹与默认折叠的「与招标文件一致，已排除」审计清单，并支持导出离线单文件 HTML 或 Markdown 报告。
   - **关键指标与排除口径（v1.0.0）**：
     - **全文一致性（含招标原文）**：在招标排除前对全部非目录、非页眉页脚段落做字符 5-gram 多重集 Dice 计算（保留重复段落计数；扫描件/空文档标 `N/A`），不受招标排除与用户白名单影响；任一对 ≥95% 时弹出红色高度雷同警告，防止两份几乎完全相同的标书因大量命中招标模板而被低重复率误导。
     - **招标整段排除 70% 覆盖率门槛**：段落剔除招标片段后若剩余规范化字数 ≥ `min_paragraph_chars`，按混合段落剔除片段并保留剩余查重；若剩余 < `min_paragraph_chars`，仅当本段招标覆盖率（区间并集覆盖规范化字数 / 段落总长）≥ 70% 时才允许整段排除，低于 70% 则保留整段参与查重并在审计清单标注「覆盖率不足，整段保留查重」。
     - **段落计数口径**：`全文段落数` = 抽取的正文段落总数（不含章节标题与页眉页脚，含目录/短文本/招标排除等被忽略段）；`参与查重段落数` = 实际进入两两文字查重及重复率分母的有效段落数；`招标已排除段落数` = 因招标基准一致而被整段排除的段落数（混合段落与低覆盖整段保留不计入）。
4. **白名单持久化位置、隐私机制与清除方法**：
   - **配置文件位置**（通过 `pathlib.Path.home()` 跨平台自动定位）：
     - Windows：`C:\Users\<你的用户名>\.bid-checker\whitelist.json`
     - macOS / Linux：`~/.bid-checker/whitelist.json`
   - **隐私保护**：在界面点击「忽略当前段落」「忽略此图」「忽略整组图片」时，配置文件**仅写入规范化文本的 SHA-256 指纹、图片 SHA-256 / pHash 哈希与简短位置标识，绝不存储标书正文或图片原数据**；重启软件后自动加载并继续生效。
   - **恢复与清除方法**：
     - 点击顶部栏 **白名单 (N)** 按钮（重启后尚未查重时也可直接打开）；
     - 可选中单条记录点击 **恢复选中段落 / 恢复选中图片**，或点击底部 **清除全部持久化白名单并重算** 一键清空磁盘配置文件；
     - 也可直接手动删除上述 `whitelist.json` 文件；若文件意外损坏，软件启动时会自动安全降级为空白名单并给出中文提示，绝不崩溃。

---

## 四、本地开发运行与测试命令（macOS / Windows 通用）

以下命令均使用项目内虚拟环境 `.venv` 执行（全程离线）：

```bash
# 1. 启动 PySide6 中文桌面界面
.venv/bin/python -m bid_checker.gui
# 或通过独立入口启动
.venv/bin/python bid_checker_app.py

# 2. 命令行查重（同时导出 Markdown 与含缩略图的离线 HTML 报告）
.venv/bin/python -m bid_checker \
  samples/bid_A_华科建设.docx samples/bid_B_启航工程.pdf samples/bid_C_智联科技.docx \
  --tender samples/tender_招标文件.docx \
  -o report.md --html-out report.html

# 3. 生成/重建测试样本（samples/*.docx、.pdf 与埋入清单.md）
.venv/bin/python scripts/generate_samples.py

# 4. 运行全部自动化测试（共 30 项：原 24 项 + 6 项招标覆盖率/全文一致性/段落计数回归测试）
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
```

---

## 五、体积裁剪评估与依赖取舍

本软件同时集成了桌面 GUI（Qt6）、PDF/Word 解析、OpenCV 图像特征与 ONNX 离线中文 OCR，在打包体积与免安装稳定性之间做了如下明确裁剪与取舍：

| 组件 | 裁剪与配置策略 | 预计体积影响（Windows 单文件 `.exe`） | 取舍说明 |
| --- | --- | --- | --- |
| **PySide6 → `PySide6-Essentials`** | `requirements.txt` 将完整 `PySide6` 替换为 `PySide6-Essentials`，同时在 `bid-checker.spec` 中 `excludes` 未使用的 `QtQml`/`QtQuick`/`QtSql`/`QtOpenGL`/`QtNetwork`/`QtWebEngine*`/`Qt3D*`/`QtCharts`/`QtMultimedia*` | 仅安装环节即省去 ~323 MB `PySide6-Addons` wheel；打包进单文件压缩后 Qt 运行时约 **35–55 MB** | 现有全部界面仅使用 `QtCore` / `QtGui` / `QtWidgets`（经全仓静态扫描确认 100% 兼容 `PySide6-Essentials`），无任何功能损失。 |
| **`rapidocr-onnxruntime` + `onnxruntime`** | 随包收集 `config.yaml` 与 3 个 PP-OCRv4 `.onnx` 模型（解压 15.4 MB）及 ONNX Runtime CPU 动态库 | 压缩后约 **35–50 MB** | 满足免安装离线证书编号识别的硬需求，不联网下载模型。**特意不排除 `sympy`/`mpmath`**，因为部分版本 `onnxruntime` 运行时可能按需导入，避免启动报 `ModuleNotFoundError`。 |
| **`opencv-python`** | `requirements.txt` 统一仅安装 `opencv-python`（不与 `opencv-python-headless` 混装） | 压缩后约 **25–35 MB** | `rapidocr-onnxruntime==1.4.4` 声明依赖 `opencv-python`；若同环境混装 `opencv-python-headless`，Windows 下会互相覆盖 `cv2/` 文件导致打包异常。 |
| **`PyMuPDF` (`pymupdf`/`fitz`) + `python-docx` + `Pillow` + `numpy` + `Shapely`** | 收集 `pymupdf` 原生库、`docx` 内置模板与 `shapely` GEOS 动态库 | 压缩后约 **35–50 MB** | 必需核心解析与几何校验依赖；漏收 `docx` 模板会导致打包后读写 Word 报错。 |
| **单文件模式 (`--onefile`) 与 `upx=False`** | `bid-checker.spec` 生成单文件 `LT-BidChecker1.0.exe` 且关闭 UPX 压缩 | 最终单文件 `LT-BidChecker1.0.exe` 预计约 **140–210 MB**（视 Windows Python 3.12 依赖小版本而定） | 单文件便于非技术用户直接拷贝与双击分发；关闭 UPX 会比开启大 ~15–25%，但可显著降低 Windows 杀毒软件误报及 `onnxruntime`/Qt DLL 加载失败概率。 |

---

## 六、已知限制（如实说明）

1. **不做整页 PDF OCR（符合第一版范围）**：遇到无文字层的扫描版 PDF 时，界面顶部告警横幅、概览表与导出报告均明确提示「扫描版 PDF（文字无法查）」并在文字矩阵标注 `N/A（扫描件）`，绝不假装 0%，图片查重与元数据检查仍正常运行。
2. **纯语义改写（零字面重合）暂不覆盖**：文字查重基于规范化字符 2-gram/3-gram，可稳定捕获改词、删句、调序；整段完全换词重写属于第二期本地小模型语义查重候选。
3. **复杂 PDF 多栏版式与极端倾斜翻拍证书**：多栏 PDF 或跨页拆段可能导致段落定位颗粒度略粗；手机大幅度斜拍/强反光/严重模糊的证书照片可能降低 OCR 字符识别率或 SIFT 特征点数。
4. **单张大图全量 OCR 的 CPU 耗时**：默认对每份标书中所有非小图标、非招标排除的有效图片执行 RapidOCR（单张 CPU 约 0.4–0.6 秒）；标书含大量现场照片时总耗时线性增长（后台线程 + 进度条保证界面不假死，并可在高级选项临时关闭 OCR 快查）。
5. **Windows 单文件 `.exe` 的启动解包与杀软误报风险**：
   - PyInstaller `--onefile` 每次双击启动会将内部文件解压至 `%TEMP%\_MEIxxxxxx`，存在约 3–8 秒冷启动延迟，且需本机临时盘至少有约 500 MB 剩余空间；
   - 未签名 `.exe` 可能触发 Windows Defender SmartScreen 或部分国产安全软件拦截，首次使用需放行；若实际部署中发现冷启动过慢或杀软误报严重，可将 `bid-checker.spec` 切换为 `--onedir` 绿色压缩包分发。
6. **macOS 本地未执行实际 Windows `.exe` 打包验证**：当前在 macOS 上完成了代码、全部自动化测试、YAML 解析与 spec 语法自检；`LT-BidChecker1.0.exe` 的真实打包与运行需在推送后由 GitHub Actions `windows-latest` 首次运行验证并在 Windows 实体机双击抽测。
