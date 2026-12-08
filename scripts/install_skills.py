#!/usr/bin/env python3
"""Install the `swarm-teamwork` skill across Antigravity, Gemini, Muse, and Claude directories."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

SKILL_NAME = "swarm-teamwork"
SOURCE_DIR = Path(__file__).resolve().parent.parent / "skills" / SKILL_NAME

PLATFORM_TARGETS = {
    "antigravity": ".agents/skills",
    "gemini": ".gemini/skills",
    "muse": ".muse/skills",
    "claude": ".claude/skills",
}


def build_muse_single_file_skill(src: Path) -> str:
    """Bundle SKILL.md + coder_bundle.md into a single markdown file for Muse Web Custom Skills UI."""
    skill_md = (src / "SKILL.md").read_text(encoding="utf-8").strip()
    muse_ref = (src / "references" / "coder_bundle.md").read_text(encoding="utf-8").strip()
    return f"{skill_md}\n\n---\n\n{muse_ref}\n"


def install_skills(target_root: Path, platforms: list[str], export_muse_md: bool = True) -> list[Path]:
    installed: list[Path] = []
    for plat in platforms:
        rel_dir = PLATFORM_TARGETS[plat]
        dest = target_root / rel_dir / SKILL_NAME
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SOURCE_DIR, dest)
        installed.append(dest)

    if export_muse_md:
        bundle_out = target_root / "muse_web_custom_skill.md"
        bundle_out.write_text(build_muse_single_file_skill(SOURCE_DIR), encoding="utf-8")
        installed.append(bundle_out)
    return installed


def main() -> int:
    parser = argparse.ArgumentParser(description="Install swarm-teamwork SKILL.md for Gemini, Antigravity, Muse, and Claude.")
    parser.add_argument("--target", default=".", help="Target repository or home directory (default: current directory)")
    parser.add_argument(
        "--platforms",
        nargs="+",
        choices=list(PLATFORM_TARGETS.keys()),
        default=list(PLATFORM_TARGETS.keys()),
    )
    parser.add_argument("--no-muse-bundle", action="store_true")
    args = parser.parse_args()

    paths = install_skills(Path(args.target).resolve(), args.platforms, export_muse_md=not args.no_muse_bundle)
    print("Installed swarm-teamwork skill targets:")
    for p in paths:
        print(f"  - {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
