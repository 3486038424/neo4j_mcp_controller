"""打包桌面端为独立 exe（PyInstaller）。

用法: python desktop/build_exe.py
产物: desktop/dist/graph-arch-desktop.exe
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parent


def main() -> None:
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--windowed",
        "--name", "graph-arch-desktop",
        "--add-data", f"{DESKTOP / 'assets'};assets",
        "--add-data", f"{DESKTOP / 'vendor'};vendor",
        "--paths", str(DESKTOP.parent / "src"),
        "--workpath", str(DESKTOP / "build"),
        "--distpath", str(DESKTOP / "dist"),
        "--specpath", str(DESKTOP / "build"),
        str(DESKTOP / "main.py"),
    ]
    print("执行:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=DESKTOP)
    print(f"\n完成: {DESKTOP / 'dist' / 'graph-arch-desktop.exe'}")
    print("注意: exe 运行时需能连接 Neo4j（读取仓库 config/settings.yaml 或同目录配置）")


if __name__ == "__main__":
    main()
