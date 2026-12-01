#!/usr/bin/env python3
"""Check the built sdist and wheel before they are published to PyPI.

Usage: python scripts/check_dist.py DIST_DIR [--tag vX.Y.Z]

Lists the contents of both archives and exits 1 when:
- DIST_DIR does not hold exactly one wheel and one sdist;
- the wheel and the sdist have different versions, or the version is not the
  tag without its leading "v" (with --tag);
- an archive holds a settings file (`.env*` other than `.env.example`), a
  `*.key` file, a `.claude/` directory or the `tests/` or `user-tests/`
  directory (some tests need a wallet key or a live gateway);
- the wheel's or the sdist's distribution name is not `swarm-provenance-mcp`;
- a file in REQUIRED is missing from the wheel or from the sdist's
  top-level directory;
- the wheel does not declare the `swarm-provenance-mcp` command.

The publish workflow (.github/workflows/publish.yml) runs it on every build.
"""

import argparse
import sys
import tarfile
import zipfile
from email.parser import HeaderParser
from pathlib import Path, PurePosixPath

DIST_NAME = "swarm-provenance-mcp"
ENTRY_POINT = "swarm-provenance-mcp = swarm_provenance_mcp.server:main_sync"
# Files that every archive must hold (the sdist under its NAME-VERSION/ prefix).
# SKILLS.md is served as the provenance://skills resource; the ABI is read at
# start-up when chain anchoring is on.
REQUIRED = (
    "swarm_provenance_mcp/server.py",
    "swarm_provenance_mcp/SKILLS.md",
    "swarm_provenance_mcp/chain/abi/DataProvenance.json",
)


def forbidden_reason(member):
    """Why an archive member must not ship, or None when it may."""
    parts = PurePosixPath(member).parts
    for part in parts:
        if part.startswith(".env") and part != ".env.example":
            return "settings file (.env*)"
        if part == ".claude":
            return "editor settings (.claude/)"
        if part in ("tests", "user-tests"):
            return f"test suite ({part}/)"
    if parts and parts[-1].endswith(".key"):
        return "key file (*.key)"
    return None


def _metadata(text):
    return HeaderParser().parsestr(text)


def read_wheel(path):
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        dist_info = [n for n in names if n.endswith(".dist-info/METADATA")]
        if len(dist_info) != 1:
            raise ValueError(f"{path.name}: expected one .dist-info/METADATA, found {len(dist_info)}")
        metadata = _metadata(wheel.read(dist_info[0]).decode("utf-8"))
        entry_points_name = dist_info[0][: -len("METADATA")] + "entry_points.txt"
        entry_points = (
            wheel.read(entry_points_name).decode("utf-8") if entry_points_name in names else ""
        )
    return names, metadata, entry_points


def read_sdist(path):
    with tarfile.open(path, "r:gz") as sdist:
        names = sdist.getnames()
        pkg_info = [n for n in names if PurePosixPath(n).parts[1:] == ("PKG-INFO",)]
        if len(pkg_info) != 1:
            raise ValueError(f"{path.name}: expected one top-level PKG-INFO, found {len(pkg_info)}")
        metadata = _metadata(sdist.extractfile(pkg_info[0]).read().decode("utf-8"))
    return names, metadata


def check(dist_dir, tag=None, out=print):
    """Return the list of problems found in DIST_DIR (empty when it may ship)."""
    dist_dir = Path(dist_dir)
    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist in {dist_dir}, found "
                f"{len(wheels)} wheel(s) and {len(sdists)} sdist(s)"]

    problems = []
    try:
        wheel_names, wheel_meta, entry_points = read_wheel(wheels[0])
        sdist_names, sdist_meta = read_sdist(sdists[0])
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, tarfile.TarError) as e:
        return [f"cannot read the archives: {e}"]

    for archive, names in ((wheels[0].name, wheel_names), (sdists[0].name, sdist_names)):
        out(f"{archive} ({len(names)} entries):")
        for name in names:
            out(f"  {name}")
            reason = forbidden_reason(name)
            if reason:
                problems.append(f"{archive}: {name}: {reason} must not ship")

    sdist_prefix = sdists[0].name[: -len(".tar.gz")]
    for archive, names, prefix in ((wheels[0].name, wheel_names, ""),
                                   (sdists[0].name, sdist_names, sdist_prefix + "/")):
        present = set(names)
        for required in REQUIRED:
            if prefix + required not in present:
                problems.append(f"{archive}: {prefix}{required} is missing")

    for archive, meta in (("wheel", wheel_meta), ("sdist", sdist_meta)):
        name = meta.get("Name") or ""
        if name != DIST_NAME:
            problems.append(f"the {archive}'s distribution name is {name!r}, expected {DIST_NAME!r}")

    version = wheel_meta.get("Version")
    if sdist_meta.get("Version") != version:
        problems.append(f"wheel version {version} differs from sdist version {sdist_meta.get('Version')}")
    if tag is not None:
        if not tag.startswith("v"):
            problems.append(f"tag {tag!r} does not start with 'v'")
        elif tag[1:] != version:
            problems.append(f"tag {tag} does not match the built version {version}")

    if ENTRY_POINT not in [line.strip() for line in entry_points.splitlines()]:
        problems.append(f"the wheel does not declare the command: {ENTRY_POINT}")

    out(f"Version: {version}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist_dir")
    parser.add_argument("--tag", help="the release tag, for example v0.3.0")
    args = parser.parse_args(argv)
    problems = check(args.dist_dir, args.tag)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
