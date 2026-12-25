# -*- mode: python ; coding: utf-8 -*-
"""标书本地离线查重软件 — PyInstaller 跨平台打包配置（目标：Windows 免安装单文件无控制台 .exe）。

在 Windows 上一条命令构建：
    pyinstaller --clean --noconfirm bid-checker.spec

构建产物：
    dist/LT-BidChecker1.0.exe（单文件 --onefile + 窗口模式 --windowed / console=False）

设计要点：
- 仅使用 pathlib / os.path 等跨平台路径写法，可在 Windows CI（windows-latest, Python 3.12）直接执行；
- 完整收集 rapidocr-onnxruntime 的 config.yaml 与 3 个 PP-OCRv4 ONNX 模型到 rapidocr_onnxruntime/models；
- 显式收集 PyMuPDF (pymupdf/fitz)、OpenCV (cv2)、onnxruntime、python-docx 模板与 Shapely 动态库；
- 搭配 requirements.txt 中的 PySide6-Essentials，并排除未使用的 Qt 模块（WebEngine/3D/Charts/Qml 等）控制体积；
- 关闭 UPX（upx=False），降低 Windows 杀毒软件误报与 onnxruntime/PySide6 DLL 解压崩溃风险。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import List, Tuple

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

SPEC_DIR = Path(SPECPATH).resolve()  # type: ignore[name-defined]
ENTRY_SCRIPT = str(SPEC_DIR / "bid_checker_app.py")

datas: List[Tuple[str, str]] = []
binaries: List[Tuple[str, str]] = []
hiddenimports: List[str] = []


def _safe_collect_data(pkg: str, **kwargs) -> List[Tuple[str, str]]:
    try:
        return collect_data_files(pkg, **kwargs)
    except Exception:
        return []


def _safe_collect_bins(pkg: str) -> List[Tuple[str, str]]:
    try:
        return collect_dynamic_libs(pkg)
    except Exception:
        return []


def _safe_collect_submodules(pkg: str) -> List[str]:
    try:
        return collect_submodules(pkg)
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 1. RapidOCR（PP-OCRv4 ONNX 模型 + config.yaml + 子模块）
# ---------------------------------------------------------------------------
datas += _safe_collect_data("rapidocr_onnxruntime")
hiddenimports += _safe_collect_submodules("rapidocr_onnxruntime")

# 显式兜底：确保 rapidocr_onnxruntime 下的 config.yaml 与全部 .onnx 模型不遗漏
_rapid_spec = importlib.util.find_spec("rapidocr_onnxruntime")
if _rapid_spec and _rapid_spec.origin:
    _rapid_root = Path(_rapid_spec.origin).resolve().parent
    _existing_dests = {(Path(src).resolve(), dst) for src, dst in datas}

    _cfg_file = _rapid_root / "config.yaml"
    if _cfg_file.is_file() and (_cfg_file.resolve(), "rapidocr_onnxruntime") not in _existing_dests:
        datas.append((str(_cfg_file), "rapidocr_onnxruntime"))

    _models_dir = _rapid_root / "models"
    if _models_dir.is_dir():
        for _onnx in sorted(_models_dir.glob("*.onnx")):
            _dest = str(Path("rapidocr_onnxruntime") / "models")
            if (_onnx.resolve(), _dest) not in _existing_dests:
                datas.append((str(_onnx), _dest))

# ---------------------------------------------------------------------------
# 2. ONNX Runtime（CPU 推理动态库与 CAPI 绑定）
# ---------------------------------------------------------------------------
binaries += _safe_collect_bins("onnxruntime")
datas += _safe_collect_data("onnxruntime", includes=["**/*.dll", "**/*.pyd", "**/*.so"])
hiddenimports += [
    "onnxruntime",
    "onnxruntime.capi",
    "onnxruntime.capi._pybind_state",
    "onnxruntime.capi.onnxruntime_pybind11_state",
]
hiddenimports += _safe_collect_submodules("onnxruntime.capi")

# ---------------------------------------------------------------------------
# 3. PyMuPDF（pymupdf + fitz 兼容壳 + 原生 MuPDF 动态库）
# ---------------------------------------------------------------------------
binaries += _safe_collect_bins("pymupdf")
datas += _safe_collect_data("pymupdf")
hiddenimports += ["fitz", "pymupdf"] + _safe_collect_submodules("pymupdf")

# ---------------------------------------------------------------------------
# 4. OpenCV（cv2 图像哈希 / SIFT / RANSAC）
# ---------------------------------------------------------------------------
binaries += _safe_collect_bins("cv2")
datas += _safe_collect_data("cv2", includes=["**/*.pyd", "**/*.dll", "**/*.so", "**/config*.py"])
hiddenimports += ["cv2"]

# ---------------------------------------------------------------------------
# 5. PySide6-Essentials（仅保留 QtCore / QtGui / QtWidgets 与 shiboken6）
# ---------------------------------------------------------------------------
hiddenimports += [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "shiboken6",
]

# ---------------------------------------------------------------------------
# 6. 文档解析与 OCR 后处理依赖（python-docx 模板、lxml、Shapely、pyclipper、PIL、PyYAML）
# ---------------------------------------------------------------------------
datas += _safe_collect_data("docx")
binaries += _safe_collect_bins("shapely")
hiddenimports += [
    "docx",
    "lxml",
    "lxml.etree",
    "lxml._elementpath",
    "PIL.Image",
    "PIL.PngImagePlugin",
    "PIL.JpegImagePlugin",
    "PIL.BmpImagePlugin",
    "PIL.TiffImagePlugin",
    "PIL.WebPImagePlugin",
    "shapely",
    "shapely.geometry",
    "pyclipper",
    "yaml",
]

# ---------------------------------------------------------------------------
# 7. 体积裁剪：排除本程序完全未使用的 Qt 大型模块与非必要第三方工具包
#    注意：不要排除 sympy/mpmath（onnxruntime 运行时可能按需导入）
# ---------------------------------------------------------------------------
excludes = [
    # Qt Addons（虽已改用 PySide6-Essentials，仍显式排除防本地/混装环境误收）
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSpatialAudio",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtHttpServer",
    # PySide6-Essentials 中本程序未使用的子模块
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtDBus",
    "PySide6.QtConcurrent",
    "PySide6.QtXml",
    "PySide6.QtNetwork",
    # 其他无关标准库/开发依赖（保留 unittest 以防部分科学计算库内部辅助模块按需引用）
    "tkinter",
    "pytest",
    "matplotlib",
    "scipy",
    "IPython",
    "jupyter",
]

# 去重保持顺序
hiddenimports = list(dict.fromkeys(hiddenimports))

a = Analysis(
    [ENTRY_SCRIPT],
    pathex=[str(SPEC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# 单文件（--onefile）+ 窗口模式（--windowed / console=False，无控制台黑框）
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="LT-BidChecker1.0",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
