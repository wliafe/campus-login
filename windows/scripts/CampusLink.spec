# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PIL import Image, ImageDraw


project_dir = Path(SPECPATH).parent
generated_dir = project_dir / "build"
generated_dir.mkdir(exist_ok=True)
icon_path = generated_dir / "CampusLink.ico"
version_path = project_dir / "scripts" / "version_info.txt"

# Generate a deterministic multi-resolution Windows icon as a build artifact.
image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((12, 12, 244, 244), radius=58, fill="#2563eb")
draw.arc((66, 78, 190, 202), 220, 320, fill="white", width=18)
draw.arc((91, 113, 165, 187), 220, 320, fill="white", width=18)
draw.ellipse((116, 169, 140, 193), fill="white")
image.save(icon_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

a = Analysis(
    [str(project_dir / "src" / "campus_link_launcher.py")],
    pathex=[str(project_dir / "src")],
    binaries=[],
    datas=[
        (str(project_dir / "src" / "campus_link" / "assets" / "app.svg"), "campus_link/assets"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name="CampusLink",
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
    name="CampusLink",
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
    name="CampusLink-portable",
)
