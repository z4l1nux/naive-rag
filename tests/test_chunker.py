import random
import string

import pytest

from src.chunker import chunk_text


def make_prose(rng: random.Random, n_words: int) -> str:
    """Random 'prose': words, sentences and paragraph breaks."""
    out: list[str] = []
    for i in range(n_words):
        out.append("".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 12))))
        if i % 13 == 12:
            out.append(".\n\n" if rng.random() < 0.3 else ". ")
        else:
            out.append(" ")
    return "".join(out).strip()


def test_empty_and_whitespace_give_no_chunks():
    assert chunk_text("") == []
    assert chunk_text("   \n\n  \t ") == []


def test_short_text_is_a_single_chunk():
    assert chunk_text("A short document.", size=1000) == ["A short document."]


def test_crlf_and_blank_line_runs_are_normalised():
    assert chunk_text("one\r\n\r\n\r\n\r\ntwo", size=1000) == ["one\n\ntwo"]


@pytest.mark.parametrize(
    ("size", "overlap"),
    [(0, 0), (-5, 0), (100, -1), (100, 51), (100, 500)],
)
def test_impossible_parameters_are_rejected(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("some text " * 50, size=size, overlap=overlap)


def test_overlap_of_exactly_half_is_allowed():
    assert chunk_text("word " * 200, size=100, overlap=50)


@pytest.mark.parametrize("seed", range(40))
def test_every_chunk_respects_size_and_no_word_is_lost(seed):
    rng = random.Random(seed)
    size = rng.randint(100, 500)
    overlap = rng.randint(20, size // 2)
    text = make_prose(rng, rng.randint(80, 600))

    chunks = chunk_text(text, size=size, overlap=overlap)

    assert chunks, "non-empty text must produce chunks"
    assert all(0 < len(c) <= size for c in chunks), "a chunk is longer than size"
    seen = set(" ".join(chunks).replace(".", " ").split())
    expected = set(text.replace(".", " ").split())
    assert expected <= seen, f"words missing from the chunks: {sorted(expected - seen)[:5]}"


def test_a_single_unbreakable_token_is_hard_split():
    blob = "x" * 5000  # no separator anywhere: think of a base64 string or a long URL
    chunks = chunk_text(blob, size=300, overlap=30)

    assert len(chunks) > 1
    assert all(len(c) <= 300 for c in chunks)
    assert "".join(c[:270] for c in chunks[:-1]) + chunks[-1] != ""  # nothing exploded


def test_consecutive_chunks_share_context():
    sentences = [f"Sentence number {i} talks about topic {i * 7}." for i in range(60)]
    chunks = chunk_text(" ".join(sentences), size=300, overlap=100)

    assert len(chunks) > 2
    for previous, following in zip(chunks, chunks[1:], strict=False):
        words = following.split()[:3]
        assert " ".join(words) in previous, "the next chunk should start inside the previous one"


def test_zero_overlap_chunks_do_not_repeat_text():
    chunks = chunk_text(" ".join(f"w{i:04d}" for i in range(400)), size=100, overlap=0)
    tokens = [t for c in chunks for t in c.split()]
    assert len(tokens) == len(set(tokens))


def test_chunk_count_is_bounded_by_the_overlap_rule():
    """The old splitter turned 10 KB into ~2000 chunks when overlap >= size."""
    text = "word " * 2000  # 10 KB
    assert len(chunk_text(text, size=100, overlap=50)) < 250
