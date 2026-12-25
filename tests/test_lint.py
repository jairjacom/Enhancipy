"""Lint: unused imports and names, and other mistakes pyflakes can see."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("pyflakes"), reason="pyflakes is not installed")
def test_pyflakes_reports_nothing():
    result = subprocess.run(
        ["pyflakes", "src", "tools", "tests", "main.py"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
