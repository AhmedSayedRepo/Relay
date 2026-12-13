"""An Android release started with the version left empty, after that
version was already released, raises it by one patch with notes."""

from tools.release_bump import app_entry, next_patch, notes, portal_entry


def test_next_patch() -> None:
    assert next_patch("1.0.7") == "1.0.8"
    assert next_patch("1.0.9") == "1.0.10"


def test_notes_are_the_merged_changes_without_pr_numbers() -> None:
    assert notes(
        [
            "Typing on a phone: the tab bar no longer covers the field (#288)",
            "Version 1.0.7 with its release notes (#287)",
            "Merge branch 'main'",
            "",
        ]
    ) == ["Typing on a phone: the tab bar no longer covers the field."]
    assert notes([]) == ["Fixes and improvements."]


def test_entries_escape_quotes_and_kotlin_templates() -> None:
    kotlin = app_entry("1.0.8", ['Show "$5"'])
    assert '"Show \\"\\$5\\""' in kotlin
    assert '"Show \\"$5\\""' in portal_entry("1.0.8", "2026-12-13", ['Show "$5"'])


def test_long_notes_wrap_for_ktlint() -> None:
    long = " ".join(["word"] * 40)
    kotlin = app_entry("1.0.8", [long])
    assert max(len(line) for line in kotlin.splitlines()) <= 100
    english = kotlin.split("en = listOf(")[1].split("ar = listOf(")[0]
    parts = [line.strip() for line in english.splitlines() if line.strip()[:2] == '"w']
    assert "".join(part.split('"')[1] for part in parts) == long
