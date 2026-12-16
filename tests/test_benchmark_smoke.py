"""Smoke test for the offline synthetic benchmark script."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_benchmark_quick_writes_synthetic_table(tmp_path: Path) -> None:
    output = tmp_path / "bench.md"
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "bench_markdown_paging.py"),
            "--quick",
            "--output",
            str(output),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    text = output.read_text(encoding="utf-8")
    assert "SYNTHETIC / FAKE API" in text
    assert "NOT live Telegram" in text
    assert "| 10 KiB | default OFF (stateless) | 3 | 3 |" in text
    assert "| 10 KiB | explicit ON (cache) | 3 | 1 |" in text
    assert "get_messages calls" in text
    assert "Bytes transferred" in text
    assert "Peak memory" in text
