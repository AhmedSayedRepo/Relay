"""Raise the one Relay version (portal and phone apps) by one patch and add
its release notes, for an Android release started with the version left
empty after that version was already released.

    python3 tools/release_bump.py 1.0.8 2026-12-13 < subjects.txt

Each stdin line is the subject of a commit merged since the last version
("Typing on a phone: the tab bar no longer covers the field (#288)"). The
notes are those subjects, in English for both languages (the apps need an
entry with the same number of lines in each).
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "frontend" / "package.json"
LOCK = ROOT / "frontend" / "package-lock.json"
PORTAL_NOTES = ROOT / "frontend" / "src" / "releaseNotes.ts"
APP_NOTES = ROOT / "android/app/src/main/java/com/relay/agent/presentation/WhatsNew.kt"
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
SKIP = re.compile(r"^(Version \d+\.\d+\.\d+|Merge |Revert \")", re.IGNORECASE)


def next_patch(version: str) -> str:
    match = VERSION.match(version)
    if not match:
        raise ValueError(f"Not an x.y.z version: {version!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return f"{major}.{minor}.{patch + 1}"


def notes(subjects: list[str]) -> list[str]:
    """One note per merged change: its subject without the PR number."""
    out: list[str] = []
    for line in subjects:
        text = re.sub(r"\s*\(#\d+\)\s*$", "", line.strip())
        if text and not SKIP.match(text) and text not in out:
            out.append(text if text.endswith(".") else text + ".")
    return out or ["Fixes and improvements."]


def _quoted(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _kotlin_string(text: str, indent: str) -> str:
    """A Kotlin string literal, wrapped at about 70 characters with " +"."""
    text = _quoted(text).replace("$", "\\$")
    words, lines, line = text.split(" "), [], ""
    for word in words:
        if line and len(line) + 1 + len(word) > 70:
            lines.append(line + " ")
            line = word
        else:
            line = f"{line} {word}" if line else word
    lines.append(line)
    cont = indent + "    "
    return (" +\n" + cont).join(f'"{part}"' for part in lines)


def portal_entry(version: str, date: str, items: list[str]) -> str:
    body = "".join(f'      "{_quoted(item)}",\n' for item in items)
    return (
        f'  {{\n    version: "{version}",\n    date: "{date}",\n'
        f"    en: [\n{body}    ],\n    ar: [\n{body}    ],\n  }},\n"
    )


def app_entry(version: str, items: list[str]) -> str:
    indent = " " * 16

    def block(name: str) -> str:
        parts = ",\n".join(indent + _kotlin_string(item, indent) for item in items)
        return f"            {name} = listOf(\n{parts}\n            )"

    return (
        f'        "{version}" to ReleaseNote(\n{block("en")},\n{block("ar")}\n'
        "        ),\n"
    )


def bump(version: str, date: str, subjects: list[str]) -> None:
    current = json.loads(PACKAGE.read_text(encoding="utf-8"))["version"]
    if VERSION.match(version) is None:
        raise ValueError(f"Not an x.y.z version: {version!r}")
    items = notes(subjects)
    for path, count in ((PACKAGE, 1), (LOCK, 2)):
        text = path.read_text(encoding="utf-8")
        text = re.sub(
            rf'"version": "{re.escape(current)}"',
            f'"version": "{version}"',
            text,
            count=count,
        )
        path.write_text(text, encoding="utf-8")
    marker = "export const releaseNotes: ReleaseNote[] = [\n"
    text = PORTAL_NOTES.read_text(encoding="utf-8")
    if marker not in text:
        raise ValueError("releaseNotes.ts: list start not found")
    PORTAL_NOTES.write_text(
        text.replace(marker, marker + portal_entry(version, date, items), 1),
        encoding="utf-8",
    )
    marker = "    val byVersion: Map<String, ReleaseNote> = mapOf(\n"
    text = APP_NOTES.read_text(encoding="utf-8")
    if marker not in text:
        raise ValueError("WhatsNew.kt: list start not found")
    APP_NOTES.write_text(
        text.replace(marker, marker + app_entry(version, items), 1),
        encoding="utf-8",
    )


if __name__ == "__main__":
    bump(sys.argv[1], sys.argv[2], sys.stdin.read().splitlines())
