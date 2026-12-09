# Chunking: splitting text

## Why split documents into chunks?

Embedding models accept a limited amount of text per input, and what does not fit is cut off or rejected. A long document cannot be embedded in one piece.

Splitting helps even when the text would fit. One vector for a whole page blends every topic on it, while a vector made from one focused passage matches a specific question better. Only the best few chunks go into the prompt, so small chunks also keep unrelated text out of it.

The ideal chunk holds **one coherent idea**: a paragraph, a section, the answer to a question.

Only file imports are chunked. Text added on the **Text** tab (`POST /api/documents`) is embedded as a single piece, so it is limited to `MAX_DOCUMENT_CHARS` (8000 characters by default). Save longer text as a `.txt` or `.md` file and import it instead.

---

## The strategy: recursive character splitter

`chunk_text(text, size=1000, overlap=150)` in [`src/chunker.py`](../src/chunker.py) cuts at the most natural boundary it can find. It tries separators from coarse to fine:

```
1. \n\n  blank line (paragraph)    preferred
2. \n    line break
3. ". "  end of a sentence         a period and a space; "?" and "!" do not count
4. " "    space between words      last resort
```

### Step by step

1. **Validate.** `size` must be at least 1, and `overlap` must be between 0 and `size // 2`, inclusive. Otherwise `chunk_text` raises `ValueError`. (The upload endpoint checks the same rule first and answers 422.)
2. **Normalize.** `\r\n` becomes `\n`, a run of three or more newlines becomes one blank line, and whitespace at both ends is trimmed. A lone `\r` is left alone.
3. **Short text.** If the result fits in `size` characters, it is returned as one chunk, however short it is.
4. **Cut at the coarsest separator.** The text is cut at blank lines. A piece under 10 characters (`MIN_CHUNK_CHARS`), such as a heading ("Setup"), a page number or "Dr", is joined to the piece after it, or to the one before it if it comes last. That way it never becomes a chunk of its own. At the word level nothing is joined.
5. **Pack.** The pieces are added one after another to the current chunk while it stays within `size`. When the next piece would not fit, the chunk is closed and the next one starts with the overlap, followed by that piece.
6. **Go finer when needed.** A piece that is still longer than `size`, typically one very long paragraph, is split again with the next separator (lines, then sentences, then words) by the same rules. Its first chunk starts with the overlap from the chunk before it.
7. **Cut blindly as a last resort.** A single word longer than `size`, such as a long URL or a base64 string, has no separator left. It is cut into windows of `size` characters that advance by `size - overlap` characters, so neighboring windows share exactly `overlap` characters.
8. **Drop a chunk the next one repeats.** A chunk no longer than `overlap` is removed when the next chunk starts with all of it. This happens to a short piece in front of a paragraph longer than `size`: that paragraph is split at a finer level, and the overlap carried into its first chunk is the whole piece, so nothing is lost.

Every chunk that comes out has at most `size` characters, counted the way Python counts them (not bytes, not tokens). [`tests/test_chunker.py`](../tests/test_chunker.py) checks this on random texts.

### The overlap

When the splitter starts a new chunk, it copies the end of the previous chunk to the front of it. The copy follows three rules:

- It is at most `overlap` characters long.
- It starts at a word boundary. If the last `overlap` characters begin in the middle of a word, that partial word is left out, so the overlap is often a little shorter than `overlap`.
- It must leave room for the new text. If the next piece is almost `size` long, the overlap shrinks, or disappears, so that the chunk still fits in `size`.

The overlap is joined to the new text with the separator of the current level: a blank line, a line break, `. ` or a space. A chunk is only closed when it holds new text, so an overlap on its own is never stored as a chunk.

If the previous chunk ends with a single word longer than the overlap (a long URL, for example), there is no word boundary to use, and the last characters are copied as they are.

### Examples

Short paragraphs: the overlap is a whole paragraph.

```python
from src.chunker import chunk_text

text = "Cats sleep a lot.\n\nDogs need walks.\n\nBirds can fly.\n\nFish live in water.\n\nHorses run fast."
chunks = chunk_text(text, size=40, overlap=20)
# chunks[0] == "Cats sleep a lot.\n\nDogs need walks."
# chunks[1] == "Dogs need walks.\n\nBirds can fly."
# chunks[2] == "Birds can fly.\n\nFish live in water."
# chunks[3] == "Fish live in water.\n\nHorses run fast."
```

Two paragraphs fit in 40 characters, three do not. Every paragraph is shorter than the 20-character overlap, so the overlap is always the last whole paragraph of the previous chunk. With `overlap=0` the same text gives three chunks and nothing is repeated.

Longer paragraphs: the overlap moves to a word boundary.

```python
text = "The quick brown fox jumps over the lazy dog.\n\nPack my box with five dozen liquor jugs."
chunks = chunk_text(text, size=70, overlap=20)
# chunks[0] == "The quick brown fox jumps over the lazy dog."
# chunks[1] == "over the lazy dog.\n\nPack my box with five dozen liquor jugs."
```

Both paragraphs together need 86 characters, so they are split. The last 20 characters of the first chunk are `s over the lazy dog.`, which starts in the middle of "jumps". The splitter moves the start to the next word boundary, so the overlap is `over the lazy dog.` (18 characters).

A word with no separator is cut into windows.

```python
token = "".join(f"{i:03d}" for i in range(84))[:250]   # "000001002003...", no spaces
chunks = chunk_text(token, size=100, overlap=20)
# lengths: 100, 100, 90
# chunks[1][:20] == chunks[0][-20:]
```

The windows start at characters 0, 80 and 160.

You can run these from the repository root with `uv run python`.

---

## Parameters

### `chunkSize` (default: 1000 characters)

The maximum length of a chunk, in **characters** and not tokens. For English prose, 1,000 characters is roughly 250 tokens. Code, numbers and many other languages need more tokens per character. Check the input limit of your embedding model and stay well below it.

The API accepts 100 to 8000. The form in the UI offers 200 to 4000, in steps of 100.

| Value | Effect |
|-------|--------|
| Smaller (e.g. 400) | Focused vectors and tighter matches, but more chunks to embed and less context in each one |
| Larger (e.g. 2000) | More context per chunk, but each vector blends more topics, so matches are blurrier and more unrelated text reaches the prompt |

For short factual questions (dates, names, definitions), smaller chunks (around 400) tend to retrieve better. For questions that need broad context (summaries, comparisons), larger chunks (around 1500) tend to work better. These are rules of thumb. Try both on your own documents.

The prompt receives `topK` chunks (3 by default, up to 20 through the API), so it carries about `topK × chunkSize` characters of context. If you shrink the chunks, consider asking for more of them. The retrieved text is capped at `MAX_CONTEXT_CHARS` (12,000 characters by default): chunks that do not fit are dropped, lowest-ranked first.

### `overlap` (default: 150 characters)

At most this many characters from the end of a chunk are repeated at the start of the next one. The real overlap is often shorter: it starts at a word boundary, and it shrinks when the next piece leaves little room (see [The overlap](#the-overlap)).

The value must be between 0 and half of `chunkSize`. The UI form moves in steps of 50 and keeps the field at or below that limit, and the API answers 422 above it. Each chunk adds only about `chunkSize - overlap` new characters, so a large overlap multiplies the number of chunks, and the embeddings to compute and store. The cap keeps that at roughly twice the count without overlap, at worst.

| Value | Effect |
|-------|--------|
| 0 | No repetition. An idea that straddles a boundary is split between two chunks |
| 10-20% of `chunkSize` | A common starting point: keeps context across boundaries without much duplication. The default, 150, is 15% of 1000 |
| Above 30% | Heavy repetition: more embeddings, more storage, and near-duplicate chunks in the results |
| 50% | The maximum accepted |

---

## File types and what is extracted

Text extraction lives in [`src/parsers.py`](../src/parsers.py). The chunker only sees the plain text it produces, with NUL characters and lone surrogates removed because PostgreSQL cannot store them.

### PDF

`pypdf` reads the text layer page by page. Pages are joined with a blank line, and pages with no extractable text are skipped. The quality depends on how the PDF was made:

- **Digital PDFs** (exported from Word, LaTeX): usually good text.
- **Scanned PDFs** (images of pages): no text is extracted and the import fails with a 422. OCR is not supported.
- **Multi-column layouts**: the reading order can come out wrong.
- **Password-protected PDFs**: rejected with a 422, unless they open with an empty password.

### DOCX

`python-docx` reads the body of the document in order. Each non-empty paragraph becomes a block of text, and each table row becomes a block with its non-empty cells joined by ` | `. Blocks are separated by blank lines. Headers, footers and footnotes are not read.

### Markdown

Read as plain UTF-8 text (a leading byte order mark is removed). Markdown syntax (`#`, `**`, `-`) stays in the chunks. Blank lines between paragraphs still work as split points. The splitter does not look at headings.

### TXT

Read as UTF-8 too. A file in another encoding is rejected with a 422 ("not valid UTF-8 text"); re-save it as UTF-8.

---

## Setting the parameters

In the web UI, open the **File** tab and set **Chunk size** (default 1000) and **Overlap** (default 150) before importing.

Through the API:

```bash
curl -X POST http://localhost:3001/api/upload \
  -F "file=@document.pdf" \
  -F "chunkSize=800" \
  -F "overlap=100"
```

The response is `{"source": "document.pdf", "chunks": 23}`. Each chunk is stored with the file name (`source_file`) and its position in the file (`chunk_index`, starting at 0). Importing a file with the same name again replaces its previous chunks.

Errors that come from chunking:

| Status | When |
|--------|------|
| 422 | `chunkSize` is outside 100-8000 or `overlap` is outside 0-4000 (a validation error with a list of problems) |
| 422 | `overlap` is more than half of `chunkSize`: `overlap must be at most half of chunkSize.` |
| 413 | The file holds more text than `MAX_CHUNKS_PER_FILE` chunks (5000 by default) of `chunkSize` characters can hold, or it splits into more chunks than that. The message suggests a larger chunk size or splitting the file |
| 422 | No text was found: an empty file, or a scanned PDF |

The [API reference](api.md) lists the other upload errors.

---

## How many chunks per file?

Each chunk holds at most `chunkSize` characters, and up to `overlap` of them repeat the previous chunk. If every chunk were full, a text would need about `length / (chunkSize - overlap)` chunks. Real text needs more, because chunks close early at paragraph boundaries instead of filling up. In a test on this repository's Markdown files, the count was about 1.3 to 1.4 times that figure:

| Text length | chunkSize 1000, overlap 150 | chunkSize 500, overlap 100 |
|-------------|-----------------------------|----------------------------|
| 3,000 characters (about 1 page) | 4-8 chunks | 8-15 chunks |
| 30,000 (about 10 pages) | 40-55 chunks | 95-115 chunks |
| 300,000 (about 100 pages) | about 465 chunks | about 1,040 chunks |

The limit is checked before any embedding work, so an oversized import fails fast. A text longer than `MAX_CHUNKS_PER_FILE × chunkSize` characters is refused before it is split, and a split that gives more than `MAX_CHUNKS_PER_FILE` chunks is refused right after. Both answer 413. Chunking itself is cheap (plain string operations, no model). The time of an import goes into the embeddings: the chunks are sent to Ollama in batches of `EMBED_BATCH_SIZE` (32 by default). The request returns once every chunk is embedded and stored. Nothing is written to the database until all the embeddings succeed, so a failure leaves the knowledge base as it was.

---

## Things to know

- **A chunk that ends at a sentence boundary has no final period.** The splitter cuts at `. ` and does not keep it. Only a period followed by a space counts as a sentence end: a paragraph whose sentences end in `?` or `!` is cut between words instead.
- **Short pieces stay with their neighbor.** A piece under 10 characters, such as the heading "Setup", is glued to the text after it. A longer one, up to `overlap` characters, in front of a paragraph longer than `chunkSize` is carried into that paragraph's first chunk as overlap, and its own chunk is dropped (step 8). When pieces are joined this way at a finer level, the blank line between them can become a single line break, a period or a space. At the word level nothing is glued, so with `overlap=0` a chunk can still be a single short word.
- **The splitter knows nothing about structure.** A heading of 10 characters or more is a piece like any other: it can end up alone in a chunk, or at the end of one while its text starts the next. Tables and code blocks are split like any other text.

---

## Possible next steps

- **Semantic chunking**: use the embeddings themselves to detect topic changes and split at those points, instead of counting characters.
- **Parent-child chunks**: store small chunks for precise retrieval, but pass a larger chunk (the "parent") to the LLM as context.
- **Page metadata**: for PDFs, store the page number of each chunk so answers can cite their source precisely.

See also [RAG concepts](rag-concepts.md) for the ideas behind chunking, and the [learning path](learning-path.md) for an exercise that compares chunk sizes on your own file.
