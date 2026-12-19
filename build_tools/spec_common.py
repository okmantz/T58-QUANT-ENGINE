"""Shared helpers for the PyInstaller spec files in this folder.

Both ``t58_desktop.spec`` and ``t58_web.spec`` import this module so the two
builds always bundle the same things. It is plain Python (no PyInstaller
import at module level) so ``tests/packaging/test_package_release.py`` can import and
check it on any machine.

Why specs instead of the long ``pyinstaller --hidden-import ...`` command
lines the workflows used before:

* ``--add-data "src;dest"`` uses ``;`` on Windows and ``:`` everywhere else.
  A spec file uses plain ``(src, dest)`` tuples, so the SAME build can be
  run and tested on Linux/macOS as well as on the Windows runner.
* The old hand-written ``--hidden-import`` list was missing most of the
  ``app`` package (licensing, optimize, search, quant_lab, live_deploy ...)
  and relied on PyInstaller's import tracing to find the rest.
  ``collect_submodules("app")`` bundles every module, so a lazily imported
  module can never be the thing that is missing in a packaged build.
* Both old workflows forgot ``config/`` (the Account tab then showed a
  fallback version) and the web build forgot ``app/ui/assets``.
"""
from __future__ import annotations

from pathlib import Path

# (source folder relative to the repo root, destination inside the bundle).
# Every entry is REQUIRED: a missing folder fails the build loudly instead of
# shipping a build that silently lacks it.
COMMON_DATA = [
    ("config", "config"),                    # config/pyproject.toml -> version shown in the Account tab
    ("strategies", "strategies"),            # built-in Strategy Library (seeded on first run)
    ("app/ui/assets", "app/ui/assets"),      # logo/icons used by the desktop UI and activation window
    ("app/search/seed_data", "app/search/seed_data"),  # starter Strategy Graveyard seed (merged on first use)
    ("research", "research"),                # bundled research papers (PDFs + reading lists) seeded into the Library on first use
]
# Starter market data bundled INTO the app so the very first run needs no import: ES, NQ and GC 1-minute history
# (dev window + sealed holdout) plus the manifests that pin the sealed slice. app.data.storage seeds these into the
# writable data folder on first launch. Folders and files are both REQUIRED, like COMMON_DATA.
STARTER_DATA_DIRS = [
    ("data/raw/ES1!", "data/raw/ES1!"),
    ("data/raw/NQ1!", "data/raw/NQ1!"),
    ("data/raw/GC1!", "data/raw/GC1!"),
]
STARTER_DATA_FILES = [
    ("data/data_pack.json", "data"),
    ("data/data_manifest.json", "data"),
]
STARTER_SYMBOLS = ("ES", "NQ", "GC")
WEB_DATA = [
    ("app/web/templates", "app/web/templates"),
    ("app/web/static", "app/web/static"),
]
# The Kalshi Trading Bot and the T58 Trade Engine (integrations/, served by app/web/embedded_apps.py). Only what the apps need at runtime is
# bundled -- their tests, CI files, Node host and Android project stay in the repo. Keep in step with KALSHI_ALLOW / TRADE_ALLOW there
# (tests/web/test_embedded_apps.py checks that). Web build only.
EMBEDDED_APP_DIRS = [
    ("integrations/kalshi_bot/css", "integrations/kalshi_bot/css"),
    ("integrations/kalshi_bot/js", "integrations/kalshi_bot/js"),
    ("integrations/kalshi_bot/icons", "integrations/kalshi_bot/icons"),
    ("integrations/trade_engine/js", "integrations/trade_engine/js"),
    ("integrations/trade_engine/icons", "integrations/trade_engine/icons"),
    ("integrations/trade_engine/knowledge", "integrations/trade_engine/knowledge"),
    ("integrations/trade_engine/tradingview", "integrations/trade_engine/tradingview"),
    ("integrations/trade_engine/resources", "integrations/trade_engine/resources"),
]
EMBEDDED_APP_FILES = [
    ("integrations/kalshi_bot/index.html", "integrations/kalshi_bot"),
    ("integrations/kalshi_bot/manifest.webmanifest", "integrations/kalshi_bot"),
    ("integrations/kalshi_bot/sw.js", "integrations/kalshi_bot"),
    ("integrations/trade_engine/index.html", "integrations/trade_engine"),
    ("integrations/trade_engine/styles.css", "integrations/trade_engine"),
    ("integrations/trade_engine/manifest.webmanifest", "integrations/trade_engine"),
    ("integrations/trade_engine/sw.js", "integrations/trade_engine"),
]
EMBEDDED_APP_DATA = EMBEDDED_APP_DIRS + EMBEDDED_APP_FILES
# The Trade Engine's Android app. Optional: a source checkout has no APK until the "Build Trade Engine Android APK" workflow produces one
# (release builds download it into this folder first). Bundled only when the file is really there.
APK_SRC = "integrations/android_apk/T58-Trade-Engine.apk"
APK_DEST = "integrations/android_apk"

# Third-party packages that are imported lazily (inside functions, by strategy
# files that are exec'd at runtime, or by entry points), so PyInstaller's static
# scan can miss them. A package that isn't installed is skipped with a warning
# by PyInstaller, never a failure.
LAZY_THIRD_PARTY = [
    "pandas", "numpy", "flask", "requests", "qrcode", "PIL",
    "sklearn", "sklearn.ensemble", "sklearn.linear_model", "sklearn.preprocessing",
    "sklearn.utils._typedefs", "sklearn.neighbors._partition_nodes",
    "scipy", "scipy.optimize", "scipy.stats", "scipy.special", "scipy.sparse",
    "lightgbm", "optuna", "cma", "reportlab", "pypdf", "alpaca", "keyring", "psutil", "pynescript", "antlr4", "rpyc", "websocket",
]

# Packages with data files / native pieces / plugin loading that need the
# heavier collect_all treatment (this is what the old workflows already did).
COLLECT_ALL = ["py7zr", "pyarrow"]

# Never needed at runtime; keeps the bundle smaller.
EXCLUDES = ["pytest", "_pytest", "IPython", "matplotlib", "notebook", "jupyter"]


def is_test_module(name: str) -> bool:
    """True for a dotted module name that belongs to a library's own test-suite
    (``pyarrow.tests.parquet.test_basic``, ``foo.testing`` is kept -- only real
    ``tests`` / ``test_*`` parts count)."""
    return any(part == "tests" or part.startswith("test_") or part == "conftest" for part in name.split("."))


def is_test_path(dest: str) -> bool:
    """True for a bundle-relative data path that sits inside a ``tests`` folder."""
    return "tests" in dest.replace("\\", "/").split("/")


def without_test_suites(hiddenimports: list[str], datas: list[tuple[str, str]]) -> tuple[list[str], list[tuple[str, str]]]:
    """Drop third-party test-suites that ``collect_all`` drags in.

    ``collect_all("pyarrow")`` alone bundles hundreds of ``pyarrow.tests.*``
    modules and data files: tens of MB nobody runs, and some of the deepest
    paths in the whole app (the ones that hit Windows' 260-character limit
    when a customer extracts into a long folder)."""
    hidden = [m for m in hiddenimports if not is_test_module(m)]
    kept = [(src, dest) for src, dest in datas if not is_test_path(dest)]
    return hidden, kept


def repo_root(spec_dir: str | Path) -> Path:
    """The repository root, given the folder the .spec file lives in."""
    return Path(spec_dir).resolve().parent


def data_entries(root: Path, *, web: bool) -> list[tuple[str, str]]:
    """PyInstaller ``datas`` tuples. Raises FileNotFoundError if a required
    folder is missing so a broken checkout cannot produce a broken build."""
    wanted = list(COMMON_DATA) + list(STARTER_DATA_DIRS) + (list(WEB_DATA) if web else [])
    entries: list[tuple[str, str]] = []
    for src, dest in wanted:
        path = root / src
        if not path.is_dir():
            raise FileNotFoundError(
                f"build_tools/spec_common.py: required folder '{src}' not found under {root} "
                f"-- refusing to build an app that is missing it."
            )
        entries.append((str(path), dest))
    for src, dest in STARTER_DATA_FILES:
        path = root / src
        if not path.is_file():
            raise FileNotFoundError(
                f"build_tools/spec_common.py: required file '{src}' not found under {root} "
                f"-- refusing to build an app that is missing it."
            )
        entries.append((str(path), dest))
    for _src, dest in STARTER_DATA_DIRS:
        _check_not_lfs_stub(root / _src)
    if web:
        entries.extend(_embedded_app_entries(root))
    return entries


def _embedded_app_entries(root: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for src, dest in EMBEDDED_APP_DIRS:
        if not (root / src).is_dir():
            raise FileNotFoundError(
                f"build_tools/spec_common.py: required folder '{src}' not found under {root} "
                f"-- the Kalshi Trading Bot / T58 Trade Engine pages would be missing from the app.")
        out.append((str(root / src), dest))
    for src, dest in EMBEDDED_APP_FILES:
        if not (root / src).is_file():
            raise FileNotFoundError(
                f"build_tools/spec_common.py: required file '{src}' not found under {root} "
                f"-- the Kalshi Trading Bot / T58 Trade Engine pages would be missing from the app.")
        out.append((str(root / src), dest))
    apk = root / APK_SRC
    if apk.is_file() and apk.stat().st_size > 100_000:
        out.append((str(apk), APK_DEST))
    return out


def _check_not_lfs_stub(folder: Path) -> None:
    """A Git LFS pointer is a ~130-byte text file. Bundling one would ship a 'dataset' that cannot be read."""
    for path in folder.rglob("*"):
        if path.is_file() and path.stat().st_size < 1024:
            with open(path, "rb") as fh:
                if fh.read(40).startswith(b"version https://git-lfs"):
                    raise FileNotFoundError(
                        f"build_tools/spec_common.py: starter data file {path} is a Git LFS pointer, not real data "
                        f"-- check out with LFS files fetched before building."
                    )
