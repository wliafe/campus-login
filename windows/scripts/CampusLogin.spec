# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PIL import Image

project_dir = Path(SPECPATH).parent
generated_dir = project_dir / "build"
generated_dir.mkdir(exist_ok=True)
source_icon_path = project_dir / "src" / "campus_login" / "assets" / "AppIcon.png"
icon_path = generated_dir / "CampusLogin.ico"
version_path = project_dir / "scripts" / "version_info.txt"


def _build_windows_ico(*, source_png: Path, target_ico: Path) -> None:
    """从与 macOS 同源的 512x512 AppIcon.png 裁去透明外边距后导出多分辨率 ICO。"""

    image = Image.open(source_png).convert("RGBA")
    bbox = image.getbbox()
    if bbox is not None:
        left, top, right, bottom = bbox
        width = right - left
        height = bottom - top
        side = max(width, height)
        pad = max(2, int(side * 0.04))
        canvas_side = side + pad * 2
        square = Image.new("RGBA", (canvas_side, canvas_side), (0, 0, 0, 0))
        cropped = image.crop(bbox)
        offset_x = (canvas_side - width) // 2
        offset_y = (canvas_side - height) // 2
        square.paste(cropped, (offset_x, offset_y), cropped)
        image = square
    image.save(
        target_ico,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


_build_windows_ico(source_png=source_icon_path, target_ico=icon_path)

UNUSED_QT_MODULES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtCharts",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtStateMachine",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHttpServer",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebSockets",
]

a = Analysis(
    [str(project_dir / "src" / "campus_login_launcher.py")],
    pathex=[str(project_dir / "src")],
    binaries=[],
    datas=[
        (str(source_icon_path), "campus_login/assets"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=UNUSED_QT_MODULES,
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CampusLogin",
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
    icon=str(icon_path),
    version=str(version_path),
)

# Directory-based fallback for systems where one-file extraction is blocked.
portable_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CampusLogin",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_path),
    version=str(version_path),
)

portable = COLLECT(
    portable_exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CampusLogin-portable",
)
