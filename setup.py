"""Setuptools build hook bundling the shared extension runtime into standalone wheels."""

from __future__ import annotations

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent
EXTENSION_RUNTIME_FILES = (
    "manifest.json",
    "background.js",
    "controller.js",
    "booking-rules.js",
    "rules.js",
    "route.js",
    "probes.js",
    "api.js",
    "content.js",
    "sidepanel.html",
    "sidepanel.css",
    "sidepanel.js",
    "offscreen.html",
    "offscreen.js",
    "icons/icon16.png",
    "icons/icon48.png",
    "icons/icon128.png",
    "sounds/alert.wav",
)


class BuildPyWithExtensionBundle(build_py):
    def run(self) -> None:
        pkg_build_dir = Path(self.build_lib) / "sjtu_tennis_toolkit"
        if pkg_build_dir.exists():
            shutil.rmtree(pkg_build_dir)
        super().run()
        src_root = ROOT / "extension"
        dest_root = pkg_build_dir / "extension_bundle"
        for rel in EXTENSION_RUNTIME_FILES:
            src = src_root / rel
            if src.is_file():
                dst = dest_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)


setup(cmdclass={"build_py": BuildPyWithExtensionBundle})
