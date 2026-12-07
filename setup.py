"""Setuptools build hook bundling extension UI assets into standalone wheels."""

from __future__ import annotations

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent
FRONTEND_FILES = (
    "sidepanel.html",
    "sidepanel.css",
    "sidepanel.js",
    "rules.js",
    "booking-rules.js",
    "route.js",
    "icons/icon16.png",
    "icons/icon48.png",
    "icons/icon128.png",
)


class BuildPyWithDesktopAssets(build_py):
    def run(self) -> None:
        super().run()
        src_root = ROOT / "extension"
        dest_root = Path(self.build_lib) / "sjtu_tennis_toolkit" / "gui" / "assets"
        for rel in FRONTEND_FILES:
            src = src_root / rel
            if src.is_file():
                dst = dest_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)


setup(cmdclass={"build_py": BuildPyWithDesktopAssets})
