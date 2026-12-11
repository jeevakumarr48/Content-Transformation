"""Vercel build step: build the React frontend so FastAPI can serve it.

Runs after Vercel installs the Python dependencies (see [tool.vercel.scripts] in pyproject.toml).
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def run(*cmd: str) -> None:
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=FRONTEND, check=True)


def main() -> None:
    if not shutil.which("npm"):
        sys.exit("npm is not available in this build environment, so the frontend cannot be built.")
    run("npm", "ci", "--no-audit", "--no-fund")
    run("npm", "run", "build")
    index = os.path.join(FRONTEND, "dist", "index.html")
    if not os.path.isfile(index):
        sys.exit("Frontend build finished but frontend/dist/index.html is missing.")
    print("frontend built:", index)


if __name__ == "__main__":
    main()
