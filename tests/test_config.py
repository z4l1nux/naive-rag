import tomllib
from pathlib import Path

import pytest

from src import __version__, config

ROOT = Path(__file__).resolve().parent.parent


def test_package_version_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert __version__ == project["version"]


class TestIntParsing:
    def test_default_when_unset_or_blank(self, monkeypatch):
        monkeypatch.delenv("SOME_SETTING", raising=False)
        assert config._int("SOME_SETTING", 7) == 7
        monkeypatch.setenv("SOME_SETTING", "  ")
        assert config._int("SOME_SETTING", 7) == 7

    def test_parses_integers(self, monkeypatch):
        monkeypatch.setenv("SOME_SETTING", "42")
        assert config._int("SOME_SETTING", 7) == 42

    def test_a_typo_names_the_variable(self, monkeypatch):
        monkeypatch.setenv("SOME_SETTING", "forty-two")
        with pytest.raises(RuntimeError, match="SOME_SETTING must be an integer"):
            config._int("SOME_SETTING", 7)


def test_documented_defaults():
    assert config.EMBEDDING_DIM == 768
    assert config.MAX_FILE_SIZE == 20 * 1024 * 1024
    assert (config.MAX_TOP_K, config.MAX_RERANK_TOP_N) == (20, 50)


def test_env_example_lists_every_variable_the_app_reads():
    """Guards against adding a setting to config.py and forgetting to document it."""
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    import re

    read_by_app = set(re.findall(r'(?:_int|os\.getenv)\(\s*"([A-Z_]+)"', source))
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z_]+)=", example, flags=re.MULTILINE))
    missing = read_by_app - documented
    assert not missing, f"add these to .env.example: {sorted(missing)}"
