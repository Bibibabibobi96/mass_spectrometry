"""Reject CR bytes in worktree files declared LF by Git."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def _git(repo_root: Path, *arguments: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *arguments],
        cwd=repo_root,
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=60,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(arguments)} failed: {message}")
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--changed-paths-file", type=Path)
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    if args.changed_paths_file is None:
        names = _git(repo_root, "ls-files", "-z").split(b"\0")[:-1]
    else:
        changed = json.loads(args.changed_paths_file.read_text(encoding="utf-8"))
        if not isinstance(changed, list) or any(
            not isinstance(name, str) or not name or "\0" in name
            or Path(name).anchor or ".." in Path(name).parts for name in changed
        ):
            parser.error("changed paths must be repository-relative strings")
        names = [name.encode("utf-8", errors="surrogateescape") for name in changed]
    attributes = _git(repo_root, "check-attr", "-z", "--stdin", "eol",
                      stdin=b"\0".join(names) + b"\0").split(b"\0")[:-1] if names else []
    if len(attributes) != 3 * len(names):
        raise RuntimeError("git check-attr returned an incomplete record")
    paths = [Path(name.decode("utf-8", errors="surrogateescape"))
             for name, attribute, value in zip(attributes[::3], attributes[1::3], attributes[2::3])
             if attribute == b"eol" and value == b"lf"]
    offenders = []
    for relative in paths:
        path = repo_root / relative
        if args.changed_paths_file is not None and not path.resolve().is_relative_to(repo_root):
            parser.error(f"changed path leaves the repository: {relative}")
        if path.is_file() and b"\r" in path.read_bytes():
            offenders.append(relative.as_posix())
    if offenders:
        raise SystemExit("REPOSITORY_TEXT_BYTES=FAIL REASON=tracked_eol_lf_contains_cr\n" + "\n".join(offenders))
    print(f"REPOSITORY_TEXT_BYTES=PASS FILES={len(paths)}")


if __name__ == "__main__":
    main()
