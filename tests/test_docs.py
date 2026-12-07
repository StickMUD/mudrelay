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


VECTORS = json.loads(_text("docs/handoff-vectors.json"))


@pytest.mark.parametrize("vector", VECTORS["accepted"], ids=lambda v: v["forwarded"])
def test_protocol_doc_shows_every_vector(vector):
    shown = vector["line"].replace("\r\n", "\\r\\n")
    assert shown in _text("docs/protocol.md")


@pytest.mark.parametrize("code", ["1000", "1001", "1009", "1011", "1013"])
def test_docs_document_every_close_code(code):
    assert code in _text("docs/protocol.md")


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
