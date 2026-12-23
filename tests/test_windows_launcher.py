"""Exercise the shipped Windows entry point without opening Qt or CATIA."""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows GUI launcher")
def test_windowless_launcher(tmp_path: Path) -> None:
    root = tmp_path / "CATIAgent 启动测试"
    (root / "scripts").mkdir(parents=True)
    exe = root / "CATIAgent.exe"
    shutil.copyfile(PROJECT / exe.name, exe)
    # The PE optional header's Subsystem must be IMAGE_SUBSYSTEM_WINDOWS_GUI.
    binary = exe.read_bytes()
    pe_offset = struct.unpack_from("<I", binary, 0x3C)[0]
    assert struct.unpack_from("<H", binary, pe_offset + 24 + 68)[0] == 2

    for name in ("run.ps1", "python_env.ps1", "check_env.py"):
        shutil.copyfile(PROJECT / "scripts" / name, root / "scripts" / name)
    (root / "requirements.txt").write_text("", encoding="utf-8")
    (root / "desktop").mkdir()
    (root / "desktop" / "__init__.py").touch()
    (root / "desktop" / "app.py").write_text(
        "import ctypes, sys\n"
        "hwnd = ctypes.windll.kernel32.GetConsoleWindow()\n"
        "print('visible', bool(hwnd and ctypes.windll.user32.IsWindowVisible(hwnd)))\n"
        "print('启动日志测试', file=sys.stderr)\n",
        encoding="utf-8",
    )
    env = {**os.environ, "CATIAGENT_PYTHON": sys.executable, "PYTHONPATH": str(root)}
    log = root / "workspace" / "logs" / "desktop.log"
    subprocess.run([exe, "-Check"], cwd=tmp_path, env=env, check=True, timeout=30)
    check = log.read_text(encoding="utf-8")
    assert sys.executable in check and "启动日志测试" not in check
    subprocess.run([exe], cwd=tmp_path, env=env, check=True, timeout=30)
    output = log.read_text(encoding="utf-8")
    assert "visible False" in output
    assert "启动日志测试" in output
