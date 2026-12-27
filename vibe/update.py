"""Refresh the Linux x86_64 wheel lock with Python 3.14 and pip."""

import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def main(version):
    if sys.version_info[:2] != (3, 14) or platform.system() != "Linux" or platform.machine() != "x86_64":
        raise SystemExit("Use Python 3.14 on Linux x86_64")
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        subprocess.run([
            sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed",
            "--only-binary=:all:", "--report", report, f"mistral-vibe=={version}",
        ], check=True)
        packages = json.loads(report.read_text())["install"]
    wheels = {}
    for package in sorted(packages, key=lambda p: p["metadata"]["name"].lower()):
        info = package["download_info"]
        url = info["url"]
        if not url.startswith("https://files.pythonhosted.org/packages/") or not url.endswith(".whl"):
            raise SystemExit(f"Expected a PyPI wheel for {package['metadata']['name']}")
        wheels[url] = info["archive_info"]["hashes"]["sha256"]
    lock = {"version": version, "wheels": wheels}
    Path(__file__).with_name("wheels.json").write_text(json.dumps(lock, indent=2) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
