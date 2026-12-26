import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--console",
            "--noupx",
            "--name",
            "OnceOnly",
            "--icon",
            str(ROOT / "tools/onceonly.ico"),
            "--specpath",
            str(ROOT / "build"),
            "--paths",
            str(ROOT / "src"),
            "--collect-data",
            "onceonly",
            "--log-level",
            "WARN",
            str(ROOT / "src/onceonly/__main__.py"),
        ],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    main()
