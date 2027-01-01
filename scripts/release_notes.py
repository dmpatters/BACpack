"""Print one version's CHANGELOG.md entry, for the text of its release page.

Run by the release workflow: python3 scripts/release_notes.py v1.2.3 CHANGELOG.md
"""
from __future__ import annotations

import sys
from pathlib import Path


def entry(changelog: str, version: str) -> str:
    """The text under "## <version>", up to the next "## " heading."""
    lines = changelog.splitlines()
    try:
        start = lines.index(f"## {version}") + 1
    except ValueError:
        return ""
    end = next((n for n in range(start, len(lines)) if lines[n].startswith("## ")), len(lines))
    return "\n".join(lines[start:end]).strip()


def main(tag: str, changelog: str) -> int:
    version = tag.removeprefix("v")
    notes = entry(Path(changelog).read_text(encoding="utf-8"), version)
    if not notes:
        print(f"{changelog} has no entry for {version}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(f"{notes}\n".encode())
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: release_notes.py TAG CHANGELOG")
    sys.exit(main(sys.argv[1], sys.argv[2]))
