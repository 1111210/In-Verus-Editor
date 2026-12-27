#!/usr/bin/env python3
"""Build the Windows onedir release using PySide6 Qt runtime."""

from __future__ import annotations

import ast
import importlib.metadata
import re
import shutil
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILD_ROOT = PROJECT_ROOT / "_build"
RELEASE_ROOT = PROJECT_ROOT / "release"
DIST_ROOT = RELEASE_ROOT / "InVerusEditor"
ARCHIVE_BASE = RELEASE_ROOT / "InVerusEditor-windows-x64"
ASSETS_DIR = PROJECT_ROOT / "assets" / "notes"


def verify_version_consistency() -> None:
    """确认打包元数据与运行时版本号一致。"""
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project_match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', pyproject)
    config_tree = ast.parse(
        (PROJECT_ROOT / "src" / "config.py").read_text(encoding="utf-8")
    )
    runtime_version = None
    for node in config_tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "VERSION"
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            runtime_version = node.value.value
            break
    if project_match is None or runtime_version is None:
        raise SystemExit("无法读取 pyproject.toml 或 src/config.py 中的版本号")
    project_version = project_match.group(1)
    if project_version != runtime_version:
        raise SystemExit(
            "版本号不一致：pyproject.toml 为 "
            f"{project_version!r}，src/config.py 为 {runtime_version!r}"
        )
    print(f"Version: {runtime_version}")


def verify_qt_runtime() -> None:
    """确认 PySide6 及发布所需的最小 Qt 控件模块可以导入。"""
    try:
        from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 依赖安装失败
        raise SystemExit(f"PySide6 is not importable: {exc}") from exc
    try:
        version = importlib.metadata.version("PySide6-Essentials")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    if not ASSETS_DIR.is_dir():
        raise SystemExit(f"note texture directory is missing: {ASSETS_DIR}")
    if not (ASSETS_DIR / "tap_6k_1.png").is_file():
        raise SystemExit("note texture set is incomplete: tap_6k_1.png is missing")
    print(f"Qt runtime: PySide6-Essentials {version} / Qt {QtCore.qVersion()}")


def build_distribution() -> Path:
    spec = PROJECT_ROOT / "packaging" / "InVerusEditor.spec"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(RELEASE_ROOT),
        "--workpath",
        str(BUILD_ROOT / "pyinstaller"),
        str(spec),
    ]
    subprocess.run(command, cwd=PROJECT_ROOT, check=True)
    if not (DIST_ROOT / "InVerusEditor.exe").is_file():
        raise SystemExit(f"build did not produce {DIST_ROOT / 'InVerusEditor.exe'}")
    shutil.copy2(PROJECT_ROOT / "README.md", DIST_ROOT / "README.md")
    shutil.copy2(PROJECT_ROOT / "LICENSE", DIST_ROOT / "LICENSE")
    # 只带仓库跟踪的示例插件；用户放在仓库 plugins/ 的其它插件不进入发行版。
    plugin_target = DIST_ROOT / "plugins" / "region_to_slides"
    shutil.copytree(
        PROJECT_ROOT / "plugins" / "region_to_slides",
        plugin_target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.log"),
    )
    return DIST_ROOT


def verify_distribution(dist: Path) -> None:
    internal = dist / "_internal"
    required = [
        dist / "README.md",
        dist / "LICENSE",
        internal / "assets" / "notes" / "tap_6k_1.png",
        internal / "assets" / "notes" / "hold_mid_9k_9.png",
    ]
    missing: list[str] = []
    for relative in ("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "qwindows.dll"):
        found = list(internal.rglob(relative))
        if not found:
            missing.append(relative)
        else:
            required.append(found[0])

    pygame_mixer = list((internal / "pygame").glob("mixer*.pyd"))
    numpy_core = list(
        (internal / "numpy" / "_core").glob("_multiarray_umath*.pyd")
    )
    if not pygame_mixer:
        raise SystemExit("release is missing the pygame mixer extension")
    if not numpy_core:
        raise SystemExit("release is missing the NumPy core extension")
    required.extend(pygame_mixer)
    required.extend(numpy_core)
    missing.extend(str(path) for path in required if not path.is_file())
    if missing:
        raise SystemExit("release is missing required files:\n" + "\n".join(missing))
    example = dist / "plugins" / "region_to_slides"
    for relative in ("plugin.json", "main.py", "README.md"):
        if not (example / relative).is_file():
            raise SystemExit(f"release is missing the bundled example plugin file: {relative}")
    if (internal / "OpenGL").exists():
        raise SystemExit("release unexpectedly contains the unused OpenGL package")
    if (internal / "_tcl_data").exists() or (internal / "_tk_data").exists():
        raise SystemExit("release contains redundant extracted Tcl/Tk data")


def make_archive(dist: Path) -> Path:
    archive = shutil.make_archive(
        str(ARCHIVE_BASE),
        "zip",
        root_dir=dist.parent,
        base_dir=dist.name,
    )
    return Path(archive)


def main() -> int:
    verify_version_consistency()
    verify_qt_runtime()
    dist = build_distribution()
    verify_distribution(dist)
    archive = make_archive(dist)
    print(f"Release directory: {dist}")
    print(f"Release archive:   {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
