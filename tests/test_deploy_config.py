"""Deploy and CI hardening (#276, #277) that a later edit could quietly undo.

Plain text checks of the files themselves, so they need no YAML library and
no server.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
SHA = re.compile(r"^[0-9a-f]{40}$")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _uses(path: Path) -> list[tuple[int, str]]:
    found = []
    for number, line in enumerate(_text(path).splitlines(), 1):
        match = re.match(r"^\s*(?:-\s+)?uses:\s*([^\s#]+)", line)
        if match:
            found.append((number, match.group(1)))
    return found


def _step(text: str, action: str) -> str:
    """The lines of the first step that uses ``action``, up to the next step."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if re.match(r"^\s*-\s+uses:\s*" + re.escape(action), line):
            dash = len(line) - len(line.lstrip())
            end = start + 1
            while end < len(lines) and (
                not lines[end].strip()
                or len(lines[end]) - len(lines[end].lstrip()) > dash
            ):
                end += 1
            return "\n".join(lines[start:end])
    return ""


def test_there_are_workflows_to_check():
    assert len(WORKFLOWS) >= 5
    assert sum(len(_uses(path)) for path in WORKFLOWS) >= 10


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_full_commit(workflow):
    """A tag can be moved to other code; a 40-character commit cannot."""
    for number, action in _uses(workflow):
        if action.startswith("./"):
            continue
        name, _, ref = action.partition("@")
        assert SHA.match(ref), f"{workflow.name}:{number} {name} is not pinned: {ref!r}"


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_a_workflow_that_can_write_keeps_the_token_out_of_git(workflow):
    """The write token is not left in .git for the installs and builds; only
    the push step gets it, from its own environment."""
    text = _text(workflow)
    if "git push" not in text and not re.search(r"contents:\s*write", text):
        return
    step = _step(text, "actions/checkout@")
    assert step, f"{workflow.name} pushes without a checkout step"
    assert re.search(
        r"persist-credentials:\s*false", step
    ), f"{workflow.name}: checkout must set persist-credentials: false"
    if "git push" not in text:
        return
    for line in text.splitlines():
        if "git push" in line:
            assert "${PUSH_TOKEN}" in line, f"{workflow.name}: {line.strip()}"
    assert "PUSH_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in text


def test_no_workflow_trusts_an_unknown_ssh_host():
    for workflow in WORKFLOWS:
        text = _text(workflow)
        assert not re.search(
            r"StrictHostKeyChecking=(no|accept-new)", text
        ), workflow.name


def test_deploy_only_talks_to_the_pinned_server_key():
    text = _text(ROOT / ".github" / "workflows" / "deploy.yml")
    pinned = re.search(r'"\$HOST (ssh-ed25519) (AAAA[0-9A-Za-z+/=]{40,})"', text)
    assert pinned, "deploy.yml must write the server's own host key"
    assert re.search(r">\s*~/\.ssh/known_hosts", text)
    ssh = [line for line in text.splitlines() if re.match(r"\s*ssh\s", line)]
    assert ssh, "deploy.yml has no ssh command"
    assert all("StrictHostKeyChecking=yes" in line for line in ssh), ssh


def test_the_llama_cpp_image_is_pinned_by_digest():
    images = re.findall(r"image:\s*(\S*llama\.cpp\S*)", _text(ROOT / "compose.yaml"))
    assert images, "compose.yaml no longer runs llama.cpp; update this test"
    for image in images:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), image


def test_install_writes_env_private_from_the_start():
    """umask 077 before .env is written, so the secrets are never readable by
    others, not even for the moment before chmod."""
    lines = _text(ROOT / "deploy" / "install.sh").splitlines()
    write = next(i for i, line in enumerate(lines) if re.search(r">\s*\.env\b", line))
    umask = [i for i, line in enumerate(lines) if re.match(r"\s*umask 077\b", line)]
    assert umask and umask[0] < write, "umask 077 must come before .env is written"
    assert any(re.match(r"\s*chmod 600 \.env\b", line) for line in lines[write:])


@pytest.mark.parametrize(
    "script", sorted((ROOT / "deploy").glob("*.sh")), ids=lambda path: path.name
)
def test_deploy_scripts_make_nothing_world_writable(script):
    assert not re.search(r"chmod\s+(-R\s+)?[0-7]?7[0-7]7\b", _text(script))


def test_export_uses_a_fresh_private_folder():
    text = _text(ROOT / "deploy" / "export-training.sh")
    assert "mktemp -d" in text
    assert "/tmp/relay-export " not in text and "/tmp/relay-export:" not in text
    assert re.search(r"umask 077 && .*zip", text)


@pytest.mark.parametrize(
    ("dockerfile", "packages"),
    [
        ("Dockerfile.reader", ["torch", "transformers", "peft"]),
        ("Dockerfile.ppocr", ["rapidocr[rtl]", "onnxruntime", "python-bidi"]),
    ],
)
def test_reader_images_install_exact_versions(dockerfile, packages):
    text = _text(ROOT / dockerfile)
    for package in packages:
        assert re.search(rf'"{re.escape(package)}==[0-9][^"]*"', text), package
