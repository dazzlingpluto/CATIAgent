"""Read-only launcher probe. Never initializes the application, .env, workspace or CATIA."""
from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path


def main() -> int:
    if sys.platform != "win32" or sys.version_info < (3, 11) or sys.maxsize <= 2**32:
        print("Requires Windows with 64-bit Python 3.11 or later.")
        return 1
    if "--base-only" in sys.argv:
        return 0
    try:
        from packaging.requirements import Requirement
    except ImportError:
        try:
            from pip._vendor.packaging.requirements import Requirement
        except ImportError:
            print("Missing packaging and pip.")
            return 1

    root = Path(__file__).resolve().parent.parent
    missing = []
    for line in (root / "requirements.txt").read_text(encoding="utf-8-sig").splitlines():
        line = line.partition("#")[0].strip()
        if not line or line.startswith("-"):
            continue
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        try:
            version = metadata.version(requirement.name)
        except metadata.PackageNotFoundError:
            missing.append(str(requirement))
        else:
            if not requirement.specifier.contains(version, prereleases=True):
                missing.append(f"{requirement} (found {version})")
    if missing:
        print("Missing or incompatible packages: " + ", ".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
