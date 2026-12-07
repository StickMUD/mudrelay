"""The shipped documents stay in step with the code."""

import json
import re
from pathlib import Path

import pytest

from mudrelay import cli, config

ROOT = Path(__file__).resolve().parent.parent


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _names(key: str, text: str) -> bool:
    # A whole name: RELAY_MAX_CONNECTIONS must not be found inside
    # RELAY_MAX_CONNECTIONS_PER_ADDRESS.
    return re.search(rf"\b{key}\b", text) is not None


@pytest.mark.parametrize("key", config.KEYS)
def test_env_example_names_every_setting(key):
    assert _names(key, _text(".env.example"))


@pytest.mark.parametrize("key", config.KEYS)
def test_readme_names_every_setting(key):
    assert _names(key, _text("README.md"))


def test_env_example_loads():
    config.load(cli.load_env_file(str(ROOT / ".env.example")))


MINIMAL = {"RELAY_GAME": "127.0.0.1:4000"}


def test_env_example_comments_show_the_defaults():
    shown = {}
    for line in _text(".env.example").splitlines():
        if m := re.fullmatch(r"# (RELAY_[A-Z_]+)=(.*)", line):
            shown[m[1]] = m[2]
    assert set(shown) | {"RELAY_GAME"} == set(config.KEYS)
    assert config.load({**MINIMAL, **shown}) == config.load(MINIMAL)


def test_readme_table_shows_the_defaults():
    row = r"^\| `(RELAY_[A-Z_]+)` \| `([^`]*)` \|"
    rows = dict(re.findall(row, _text("README.md"), re.MULTILINE))
    # RELAY_GAME has no default, and RELAY_DENY_ORIGINS is shown as "empty".
    assert set(rows) == set(config.KEYS) - {"RELAY_GAME", "RELAY_DENY_ORIGINS"}
    assert config.load({**MINIMAL, **rows}) == config.load(MINIMAL)


VECTORS = json.loads(_text("docs/handoff-vectors.json"))


@pytest.mark.parametrize("vector", VECTORS["accepted"], ids=lambda v: v["forwarded"])
def test_protocol_doc_shows_every_vector(vector):
    shown = vector["line"].replace("\r\n", "\\r\\n")
    assert f"| `{vector['forwarded']}` | `{shown}` |" in _text("docs/protocol.md")


@pytest.mark.parametrize("code", ["1000", "1001", "1009", "1011", "1013"])
def test_docs_document_every_close_code(code):
    assert f"| `{code}` |" in _text("docs/protocol.md")


SERVER = _text("src/mudrelay/server.py")


def test_protocol_doc_shows_every_close_reason():
    closes = re.findall(r'\.close\((\d{4}), "([^"]+)"\)', SERVER)
    assert len(closes) >= 3
    for code, reason in closes:
        assert f"| `{code}` | `{reason}` |" in _text("docs/protocol.md")


def test_protocol_doc_shows_every_refusal_body():
    bodies = re.findall(r'HTTPStatus\.FORBIDDEN,\s*"([^"]+)\\n"', SERVER)
    assert len(bodies) == 3
    for body in bodies:
        assert f"| `403` | `{body}` |" in _text("docs/protocol.md")


def _public_files() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "SECURITY.md", ROOT / ".env.example"]
    for folder in ("docs", "deploy"):
        files += [
            p
            for p in (ROOT / folder).rglob("*")
            if p.is_file() and "superpowers" not in p.relative_to(ROOT).parts
        ]
    return files


def test_no_private_references():
    files = _public_files()
    assert ROOT / "deploy" / "mudrelay.service" in files
    for path in files:
        text = path.read_text(encoding="utf-8").lower()
        assert "stickmud.com" not in text, path
        assert "/stickmud/stickmud" not in text, path
