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


def _safe_clean_build_pkg_dir(
    build_lib: str | Path,
    build_base: str | Path,
    *,
    repo_root: Path = ROOT,
) -> bool:
    """Delete staged package output only when *build_lib* lives inside *build_base* and not in *repo_root*."""
    resolved_lib = Path(build_lib).resolve()
    resolved_base = Path(build_base).resolve()
    resolved_root = repo_root.resolve()
    source_pkg = (resolved_root / "sjtu_tennis_toolkit").resolve()
    pkg_build_dir = (resolved_lib / "sjtu_tennis_toolkit").resolve()

    if pkg_build_dir == source_pkg or resolved_lib == resolved_root:
        return False
    if not resolved_lib.is_relative_to(resolved_base):
        return False
    if pkg_build_dir.exists():
        shutil.rmtree(pkg_build_dir)
        return True
    return False


class BuildPyWithExtensionBundle(build_py):
    def run(self) -> None:
        is_editable = bool(getattr(self, "editable_mode", False) or getattr(self, "inplace", False))
        build_base = Path(self.get_finalized_command("build").build_base).resolve()
        if not is_editable:
            _safe_clean_build_pkg_dir(self.build_lib, build_base)
        super().run()
        if not is_editable and Path(self.build_lib).resolve() != ROOT.resolve():
            src_root = ROOT / "extension"
            dest_root = Path(self.build_lib) / "sjtu_tennis_toolkit" / "extension_bundle"
            for rel in EXTENSION_RUNTIME_FILES:
                src = src_root / rel
                if src.is_file():
                    dst = dest_root / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)


if __name__ == "__main__":
    setup(cmdclass={"build_py": BuildPyWithExtensionBundle})
