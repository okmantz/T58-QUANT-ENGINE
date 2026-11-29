"""Playground toys: the game rules are plain JS, so Node runs them without a browser. Also checks the section registry matches the scripts."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "web" / "static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_playground_engine_tests_pass():
    r = subprocess.run([NODE, str(ROOT / "tests" / "web" / "js" / "pg_engine_test.js")], capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "node engine tests passed" in r.stdout


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("name", sorted(p.name for p in STATIC.glob("pg-*.js")))
def test_playground_scripts_parse(name):
    r = subprocess.run([NODE, "--check", str(STATIC / name)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_every_listed_toy_is_registered_exactly_once_and_none_are_duplicated():
    from app.web.pages_routes import PLAYGROUND_SECTIONS

    js = "\n".join(p.read_text(encoding="utf-8") for p in STATIC.glob("pg-*.js"))
    registered = re.findall(r"PG\.register\('([a-z]+)',\s*'([a-z0-9]+)'", js)
    assert len(registered) == len(set(registered)), "a toy is registered twice"
    listed = [(sec, tid) for sec, meta in PLAYGROUND_SECTIONS.items() for _, tid in meta["toys"]]
    assert sorted(listed) == sorted(registered)
    titles = [name for meta in PLAYGROUND_SECTIONS.values() for name, _ in meta["toys"]]
    assert len(titles) == len(set(titles)), "two tabs share a name"
    assert "storm" not in [t for _, t in listed]
