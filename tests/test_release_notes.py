"""The release workflow puts the version's changelog entry on the release page."""
from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release_notes.py"

CHANGELOG = """# Changelog

## Unreleased

- Not out yet.

## 1.1.10

- Ten – with a dash.

### Upgrade

- Stop first.

## 1.1.1

- One.
"""


def _notes(tag: str, changelog: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), tag, str(changelog)], capture_output=True, stdin=subprocess.DEVNULL, timeout=60
    )


def _text(run: subprocess.CompletedProcess[bytes]) -> str:
    assert run.returncode == 0, run.stderr
    return run.stdout.decode("utf-8").replace("\r\n", "\n")


def test_prints_only_the_tagged_versions_entry(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    assert _text(_notes("v1.1.10", changelog)) == "- Ten – with a dash.\n\n### Upgrade\n\n- Stop first.\n"
    assert _text(_notes("v1.1.1", changelog)) == "- One.\n"


def test_a_version_without_an_entry_fails_and_prints_no_notes(tmp_path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG + "\n## 1.0.0\n\n", encoding="utf-8")
    for tag in ("v1.1", "v1.0.0"):  # no such heading; a heading with nothing under it
        run = _notes(tag, changelog)
        assert run.returncode != 0
        assert run.stdout == b""
        assert tag.removeprefix("v").encode() in run.stderr


def test_the_current_version_has_an_entry():
    """Caught here, before the tag: the workflow would stop with the page not made."""
    with open(ROOT / "pyproject.toml", "rb") as handle:
        version = tomllib.load(handle)["project"]["version"]
    assert _text(_notes(f"v{version}", ROOT / "CHANGELOG.md")).startswith("- ")


def test_the_release_workflow_creates_the_page_from_the_entry():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    release_job = workflow.partition("\n  release:\n")[2]
    assert "actions/checkout@" in release_job
    assert 'python3 scripts/release_notes.py "$GITHUB_REF_NAME" CHANGELOG.md > notes.md' in release_job
    assert "--notes-file notes.md --generate-notes" in release_job
