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
    # No separator anywhere: think of a base64 string or a long URL.
    blob = "".join(random.Random(11).choices(string.ascii_letters + string.digits, k=5000))
    chunks = chunk_text(blob, size=300, overlap=30)

    assert len(chunks) > 1
    assert all(len(c) <= 300 for c in chunks)
    # Each piece repeats the last 30 characters of the one before it; nothing else is lost.
    assert chunks[0] + "".join(c[30:] for c in chunks[1:]) == blob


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


# --- regressions found in review ---------------------------------------------------------


def _paragraph(rng: random.Random, n_chars: int) -> str:
    text = make_prose(rng, n_chars // 5 + 10)
    return text[:n_chars].rsplit(" ", 1)[0] + "."


def test_overlap_is_never_emitted_as_a_chunk_of_its_own():
    """A 593-char paragraph followed by a 1279-char one used to yield [593, 150, 966, 443]:
    the 150-char chunk was just the tail of the first one, stored and embedded for nothing."""
    rng = random.Random(7)
    text = _paragraph(rng, 593) + "\n\n" + _paragraph(rng, 1279)
    chunks = chunk_text(text, size=1000, overlap=150)

    assert all(len(c) <= 1000 for c in chunks)
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after not in before
        assert before not in after


@pytest.mark.parametrize("seed", range(40))
def test_no_chunk_is_repeated_inside_its_neighbour(seed):
    rng = random.Random(1000 + seed)
    size = rng.randint(100, 600)
    overlap = rng.randint(0, size // 2)
    lengths = [rng.choice([20, 60, 300, 900, 1500]) for _ in range(rng.randint(2, 8))]
    paragraphs = [_paragraph(rng, n) for n in lengths]

    chunks = chunk_text("\n\n".join(paragraphs), size=size, overlap=overlap)

    assert all(0 < len(c) <= size for c in chunks)
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after not in before
        assert before not in after


@pytest.mark.parametrize("overlap", [0, 50, 150])
def test_a_short_heading_stays_with_the_text_it_introduces(overlap):
    """'Intro' (5 characters) used to be dropped as noise, taking the section title with it."""
    rng = random.Random(3)
    chunks = chunk_text("Intro\n\n" + _paragraph(rng, 1279), size=1000, overlap=overlap)

    assert chunks[0].startswith("Intro")
    assert len(chunks[0]) > 100, "the heading must not be a chunk of its own"


def test_headings_inside_a_long_document_survive():
    rng = random.Random(5)
    body = [_paragraph(rng, 700) for _ in range(3)]
    document = "\n\n".join([body[0], "Setup", body[1], "FAQ", body[2]])

    chunks = chunk_text(document, size=400, overlap=60)

    for heading in ("Setup", "FAQ"):
        holder = next(c for c in chunks if heading in c)
        assert len(holder) > len(heading) + 20, f"{heading!r} ended up alone in a chunk"


def test_a_short_last_paragraph_is_kept_even_without_overlap():
    chunks = chunk_text("A" * 95 + "\n\nFin.", size=100, overlap=0)

    assert any("Fin." in c for c in chunks)


def test_a_document_that_is_only_a_few_characters_is_kept():
    assert chunk_text("Hi!", size=100, overlap=0) == ["Hi!"]


def test_chunk_boundaries_do_not_start_in_the_middle_of_a_word():
    sentences = [f"Sentence number {i} talks about topic {i * 7}." for i in range(60)]
    text = " ".join(sentences)
    chunks = chunk_text(text, size=300, overlap=100)

    vocabulary = set(text.replace(".", " ").split())
    for chunk in chunks:
        first_word = chunk.split()[0].strip(".")
        assert first_word in vocabulary, f"chunk starts inside a word: {chunk[:20]!r}"


def test_repetitive_text_is_not_collapsed():
    """Identical neighbouring chunks are legitimate: boilerplate, log lines, repeated rows."""
    text = (
        "HNSW is a graph based index for approximate nearest neighbour search. "
        "Cats are small carnivorous mammals that like fish and warm milk. "
        "PostgreSQL stores relational data in tables made of rows and columns. "
    ) * 12

    chunks = chunk_text(text, size=300, overlap=40)

    assert len(chunks) >= 8
    assert sum(len(c) for c in chunks) >= len(text.strip())


def test_a_heading_shorter_than_the_overlap_is_not_stored_twice():
    heading = "Chapter 1: Getting Started"
    chunks = chunk_text(
        heading + "\n\n" + "This is a sentence about setup. " * 60, size=400, overlap=60
    )

    assert chunks[0].startswith(heading)
    assert len(chunks[0]) > 3 * len(heading), "the heading was kept as a chunk of its own"
    assert sum(c.count(heading) for c in chunks) == 1
