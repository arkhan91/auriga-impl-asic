#!/usr/bin/env python3
"""Fetch the Auriga design at the commit this repository is pinned to.

This repository records the design commit in `auriga.commit` and keeps the design in the
untracked directory `auriga/`. A git submodule is not possible here: this repository uses
SHA-256 object names and the design repository uses SHA-1, and git cannot link the two.

    python3 scripts/sync_design.py            clone or update auriga/ to the pinned commit
    python3 scripts/sync_design.py --check    report whether auriga/ is at the pinned commit
    python3 scripts/sync_design.py --update   pin the commit that auriga/ has checked out

To move to a newer design: `git -C auriga fetch && git -C auriga checkout <commit>`, run
`--update`, test, and commit `auriga.commit`.
"""
import argparse
import pathlib
import subprocess
import sys

DEFAULT_URL = "https://github.com/arkhan91/auriga.git"


def git(directory, *args, check=True):
    result = subprocess.run(["git", "-C", str(directory), *args],
                            capture_output=True, text=True)
    if check and result.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed in {directory}:\n{result.stderr.strip()}")
    return result


def has_head(design) -> bool:
    return git(design, "rev-parse", "--verify", "HEAD", check=False).returncode == 0


def head(design) -> str:
    return git(design, "rev-parse", "HEAD").stdout.strip()


def dirty(design) -> bool:
    return bool(git(design, "status", "--porcelain").stdout.strip())


def has_commit(design, commit) -> bool:
    return git(design, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode == 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=DEFAULT_URL, help="design repository to clone")
    parser.add_argument("--root", default=None, help="repository root (default: this file's)")
    parser.add_argument("--check", action="store_true", help="report only")
    parser.add_argument("--update", action="store_true", help="pin the current checkout")
    parser.add_argument("--force", action="store_true", help="switch even if auriga/ has local changes")
    args = parser.parse_args()

    root = (pathlib.Path(args.root).resolve() if args.root
            else pathlib.Path(__file__).resolve().parent.parent)
    pin_file = root / "auriga.commit"
    design = root / "auriga"
    pinned = pin_file.read_text(encoding="ascii").split()[0] if pin_file.exists() else ""

    if args.update:
        if not (design / ".git").exists():
            sys.exit(f"{design} is not a git checkout")
        if dirty(design) and not args.force:
            sys.exit("auriga/ has local changes; commit them in the design repository or use --force")
        pin_file.write_text(head(design) + "\n", encoding="ascii")
        print(f"Pinned the design to {head(design)}")
        return

    if not pinned:
        sys.exit(f"{pin_file} is missing or empty")

    if args.check:
        if not (design / ".git").exists():
            sys.exit(f"{design} is missing; run: python3 scripts/sync_design.py")
        current = head(design)
        where = "at the pinned commit" if current == pinned else f"at {current}, not the pinned commit"
        print(f"auriga/ is {where} ({pinned})" + ("; has local changes" if dirty(design) else ""))
        sys.exit(0 if current == pinned and not dirty(design) else 1)

    fresh = False
    if not (design / ".git").exists():
        if design.exists() and any(design.iterdir()):
            sys.exit(f"{design} exists but is not a git checkout")
        print(f"Cloning {args.url} into {design}")
        subprocess.run(["git", "clone", "--no-checkout", args.url, str(design)], check=True)
        fresh = True

    if not has_commit(design, pinned):
        git(design, "fetch", "origin")
    if not has_commit(design, pinned):
        sys.exit(f"Commit {pinned} is not in the design repository. Push the design repository "
                 "first, or move the pin with --update.")
    # A clone made without checkout has an empty work tree even when HEAD is the pinned commit.
    if not fresh and has_head(design) and head(design) == pinned:
        print(f"auriga/ is already at {pinned}")
        return
    if not fresh and has_head(design) and dirty(design) and not args.force:
        sys.exit("auriga/ has local changes; commit or discard them, or use --force")
    git(design, "checkout", "--detach", pinned)
    print(f"auriga/ is now at {pinned}")


if __name__ == "__main__":
    main()
