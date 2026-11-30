"""This program's version and where it comes from.

A checkout tells its own: `git describe` (the last release tag, and how far
past it: 1.1.4-7-g2fd914e). A copy without git -- the launcher installed in
the tools folder, the AppImage -- reads _version.txt, which install_app and
the AppImage build write beside this file. Standard library only.
"""
import subprocess
from pathlib import Path

REPOSITORY = "https://github.com/leamare/dota2-tools-linux"
STAMP = Path(__file__).with_name("_version.txt")


def from_git(root=None):
    """`git describe` of the checkout this file is in (or root), else None."""
    root = Path(root or Path(__file__).resolve().parents[1])
    if not (root / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--always", "--dirty"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def version():
    """The version: the checkout's, else the stamp's, else "unknown"."""
    found = from_git()
    if found:
        return found
    try:
        return STAMP.read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def stamp(folder, value=None):
    """Write the version (default: this checkout's) into `folder`'s copy of
    this package, for a copy that has no git."""
    value = value or from_git() or version()
    (Path(folder) / STAMP.name).write_text(value + "\n")
    return value
