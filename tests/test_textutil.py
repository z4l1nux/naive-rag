import pytest

from src.textutil import clean_text, redact_url
from tests.helpers import url_with_credentials


class TestCleanText:
    def test_nul_and_lone_surrogates_are_removed(self):
        assert clean_text("a\x00b\ud800c\udfffd") == "abcd"

    def test_everything_else_is_left_alone(self):
        text = "café — ação\n\tπ 😀 <b>&amp;</b>"
        assert clean_text(text) == text

    def test_the_result_can_be_encoded_as_utf8(self):
        clean_text("x\ud83d y").encode("utf-8")  # would raise on a lone surrogate


class TestRedactUrl:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            (url_with_credentials("host:11434", "user", "s3cret"), "http://host:11434"),
            ("http://token@host/path", "http://host/path"),
            ("https://u:p@a.example/x?y=1", "https://a.example/x?y=1"),
            ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
            ("http://host/path@with-at", "http://host/path@with-at"),
            ("not a url", "not a url"),
        ],
    )
    def test_cases(self, url, expected):
        assert redact_url(url) == expected
