"""The tool must print any wiki page, whatever code page the console has."""
import os
import subprocess
import sys
from pathlib import Path


def test_output_is_utf8_on_a_turkish_console():
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONIOENCODING": "cp1254"}
    code = (
        "import sys; sys.argv = ['poe2_tool.py', 'gems', '--name', 'x']\n"
        "sys.path.insert(0, '.')\n"
        "from scripts import poe2_tool as t\n"
        "t.search_gems = lambda *a: {'text': '\\u2191 \\u015f'}\n"
        "t.main()\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert "\u2191 \u015f" in done.stdout.decode("utf-8")
