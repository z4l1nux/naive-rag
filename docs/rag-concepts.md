# RAG concepts

The ideas behind this project, from the intuition up. Each section points to the code that implements the idea.

## What is RAG?

**RAG** stands for Retrieval-Augmented Generation: retrieve relevant text first, then generate an answer from it.

A language model (LLM) on its own has two structural problems:

| Problem | What happens |
|---------|--------------|
| Frozen knowledge | The model knows nothing that happened after its training, and nothing about your private documents |
| Hallucination | It can write answers that sound right but are wrong |

RAG helps with both by giving the model a **knowledge base it can consult at question time**. Instead of answering from what it memorized, the system first **searches** the knowledge base for the passages most relevant to the question, and only then asks the model to **generate** an answer based on them. It is the difference between a closed-book and an open-book exam.

```
Without RAG:  Question ──► LLM ──► Answer (may hallucinate)

With RAG:     Question ──► Search the knowledge base ──► LLM + retrieved text ──► Answer based on that text
```

RAG reduces hallucination. It does not remove it: see [Grounding and hallucinations](#grounding-and-hallucinations).

### Retrieval and generation are separate jobs

Two different models take part. The **embedding model** turns text into vectors so it can be searched by meaning. It never writes text. The **language model** writes the answer. It never searches. In this project the embeddings always come from Ollama ([`src/embeddings.py`](../src/embeddings.py)), and the answer comes from Ollama or from a llama.cpp server ([`src/rag.py`](../src/rag.py)).

The split tells you where to look when an answer is wrong. If the right passage is not among the retrieved sources, it is a **retrieval** problem: the chunking, the embedding model, how many chunks you retrieve. If the passage is there but the answer ignores or misreads it, it is a **generation** problem: the prompt or the model. That is why the UI shows every source next to its similarity score.

---

## The pipeline in two phases

### Phase 1: indexing (once per document)

```
File (PDF, DOCX, Markdown or text)
       │
       ▼
Parser                  ← extracts plain text                          src/parsers.py
       │
       ▼
Chunker                 ← splits it into pieces                        src/chunker.py
       │
       ▼
Embedding model         ← turns each chunk into a vector               src/embeddings.py
       │
       ▼
pgvector (PostgreSQL)   ← stores chunk and vector, with an HNSW index  src/db.py
```

Each chunk is converted into a vector and stored. This happens once per import, and importing a file again replaces its chunks instead of duplicating them. Text typed on the **Text** tab skips the parser and the chunker: it is embedded and stored as a single piece.

### Phase 2: querying (once per question)

```
User question
       │
       ▼
Embed the question      ← same model that embedded the chunks
       │
       ▼
Vector search           ← cosine distance, pgvector's <=> operator     src/db.py
       │
       ▼
Closest chunks          ← top-K, 3 by default (a cross-encoder can reorder them, see Reranking)
       │
       ▼
Prompt                  ← instructions + retrieved chunks + question   src/rag.py
       │
       ▼
LLM                     ← writes the answer, streamed token by token
```

**In three verbs:** Encode → Retrieve → Generate.

---

## What are embeddings?

An **embedding** is a numerical representation of the meaning of a text: a list of numbers (a vector).

Texts with similar meanings get vectors that point in similar directions. Unrelated texts get vectors that point elsewhere. Picture a map where every text is a dot and texts about the same thing sit close together. Real embeddings have hundreds of dimensions instead of two, and no single number has an obvious meaning on its own: the meaning is in the pattern across all of them.

A toy example with two dimensions (the numbers are made up for illustration):

| Text | Toy vector | Cosine similarity with "dog" | Angle |
|------|------------|------------------------------|-------|
| dog | (9, 1) | 1.00 | 0° |
| puppy | (8, 2) | 0.99 | 8° |
| stock market | (1, 9) | 0.22 | 77° |

In practice the vectors have hundreds of numbers (this project's default model produces 768), but the idea is the same: **closeness in space means similarity in meaning**.

Similar does not mean equal, though. Embeddings capture what a text is about better than what it claims. "The drug is safe" and "The drug is not safe" are about the same thing, so their vectors are often close. A high similarity score means "related", not "correct".

### How this project makes embeddings

```python
# src/embeddings.py (simplified)
response = await client.embed(model=config.EMBED_MODEL, input=texts)   # Ollama /api/embed
vectors = response.embeddings   # one list of 768 numbers per text
```

The default model is `embeddinggemma:latest`. It returns 768 numbers per text, `EMBEDDING_DIM` must match, and each vector is stored in the `embedding` column of the `documents` table (`vector(768)`). Chunks are sent in batches of `EMBED_BATCH_SIZE` (32 by default).

A question and a chunk can only be compared if the same model embedded both, so re-import your documents if you change `EMBED_MODEL`. Some models are also trained with a short prefix in front of questions and another in front of documents (EmbeddingGemma: `task: search result | query: ` and `title: none | text: `). `EMBED_QUERY_PREFIX` and `EMBED_DOCUMENT_PREFIX` add them. They are empty by default, and chunks stored without a prefix must be re-imported if you turn them on.

---

## Cosine similarity

To compare two texts, compare their vectors. The usual measure is **cosine similarity**: the cosine of the angle between the two vectors.

### Formula

```
cos(θ) = (A · B) / (‖A‖ × ‖B‖)
```

Where:
- `A · B` = dot product: `A[0]×B[0] + A[1]×B[1] + ... + A[n]×B[n]`
- `‖A‖` = norm (length) of vector A: `√(A[0]² + A[1]² + ...)`

### Reading the numbers

| Angle | cos(θ) | Meaning |
|-------|--------|---------|
| θ ≈ 0° | → 1 | Almost the same direction: very similar texts |
| θ = 90° | → 0 | Orthogonal: no relation, as far as the model can tell |
| θ ≈ 180° | → -1 | Opposite directions. Possible in theory, but text embeddings rarely get there |

Scores from text embedding models usually land between 0 and 1, and what counts as a "high" score depends on the model. Compare scores within one model and one knowledge base, not across models.

### A numeric example in Python

```python
import math

def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(ai * bi for ai, bi in zip(a, b))
    norm_a = math.sqrt(sum(ai * ai for ai in a))
    norm_b = math.sqrt(sum(bi * bi for bi in b))
    return dot / (norm_a * norm_b)

v1 = [1, 2, 3]
v2 = [4, 5, 6]
# dot = 1×4 + 2×5 + 3×6 = 32
# norm_a = √14 ≈ 3.742  |  norm_b = √77 ≈ 8.775
# similarity = 32 / (3.742 × 8.775) ≈ 0.975  ← pointing almost the same way
```

The teaching script [`rag.py`](../rag.py) does the same with NumPy over eleven sentences, with no database.

### Why cosine and not Euclidean distance?

Cosine looks only at the **direction** of the vectors and ignores their length. Many embedding models return vectors scaled to length 1, and for those, cosine similarity and Euclidean distance rank results in exactly the same order, so the choice is mostly a convention. Cosine is the usual one for text embeddings, and it is what this project's index is built for.

### In pgvector

pgvector's `<=>` operator returns the cosine **distance**, which is `1 − similarity`: 0 for the same direction, 1 for unrelated, 2 for opposite. Sorting by distance ascending is sorting by similarity descending. This is the project's query (`find_similar` in [`src/db.py`](../src/db.py)):

```sql
SELECT id, content, source_file,
       ROUND((1 - (embedding <=> %(emb)s::vector))::numeric, 4) AS similarity
FROM documents
ORDER BY embedding <=> %(emb)s::vector   -- smaller distance = more similar
LIMIT %(k)s
```

`%(emb)s` and `%(k)s` are bound parameters, and the cast is `halfvec` instead of `vector` when `EMBEDDING_DIM` is above 2000. `1 - distance` turns the distance back into the similarity shown next to each source in the UI.

The query returns the K nearest chunks however far away they are. There is no minimum similarity, so a question the documents do not cover still gets sources, just unrelated ones.

---

## HNSW: the vector index

Comparing the question with every stored vector is fine for a thousand chunks and slow for millions. An **HNSW** (Hierarchical Navigable Small World) index avoids the full scan. This project creates one in pgvector:

```sql
CREATE INDEX IF NOT EXISTS documents_embedding_hnsw_idx
ON documents USING hnsw (embedding vector_cosine_ops);
```

HNSW organizes the vectors in a graph with several layers. The top layers hold only a few vectors, with long links between them, like express lanes. The bottom layer holds all of them. A search starts at the top, hops toward the question, drops a layer, and repeats until it reaches the bottom layer, where it collects the nearest neighbors. It only looks at a small fraction of the vectors.

The index is used only by queries that sort by the same operator it was built for, such as `ORDER BY embedding <=> ... LIMIT k`. The `vector_cosine_ops` part ties it to cosine distance.

| Property | Value |
|----------|-------|
| Result | Approximate nearest neighbors: usually the true ones, occasionally not (pgvector's `hnsw.ef_search` trades speed for accuracy) |
| Search cost | Grows slowly with the number of vectors (roughly logarithmically), not linearly |
| Training step | None: it works from the first row, unlike IVFFlat, pgvector's other index type |
| Dimension limit, `vector` | 2000 |
| Dimension limit, `halfvec` | 4000 |

An HNSW scan returns at most `hnsw.ef_search` rows (40 by default), however large the `LIMIT` is. So `find_similar` sets `hnsw.ef_search` to the number of rows it asks for, and never below 40, for that query only.

> The project uses `vector` for `EMBEDDING_DIM` up to 2000 and `halfvec` (16-bit numbers instead of 32-bit) from 2001 to 4000, chosen automatically (the index then uses `halfvec_cosine_ops`). Above 4000 the app refuses to start.

---

## Why chunking?

Embedding models take a limited amount of text, and one vector for a long document blurs everything in it together. So documents are split into **chunks**, ideally one coherent idea each, and every chunk gets its own vector. Chunk size and overlap are among the main quality knobs of a RAG system: too small and a chunk loses its context, too large and its vector matches nothing in particular.

The splitter is [`src/chunker.py`](../src/chunker.py). [Chunking](chunking.md) explains the algorithm, the parameters and how to choose them.

---

## Reranking: bi-encoder vs cross-encoder

Vector search is a **bi-encoder** design. The question and every chunk are turned into vectors separately (the chunks long before the question arrives) and then compared with a cheap formula. It is fast, but each text is squeezed into a single vector without seeing the other, so it is a coarse judge of relevance.

A **cross-encoder** reads the question and one chunk *together* and scores the pair. It is usually more accurate, but nothing can be precomputed: it runs the model once per (question, chunk) pair at question time, which is too slow for a whole knowledge base.

So the two are combined. Vector search shortlists `top_n` candidates, and the cross-encoder scores each one and keeps the best `top_k` for the prompt:

```
pgvector ──► top-N candidates ──► cross-encoder ──► top-K chunks for the prompt
```

A reranker can only reorder what vector search returned. If the right chunk is not among the N candidates, it cannot be rescued.

In this project reranking is optional (it needs the `rerank` extra: `uv sync --extra rerank`) and lives in [`src/reranker.py`](../src/reranker.py). You switch it on and off from the **Reranker** panel. It defaults to 10 candidates and 3 kept, and while it is on, the panel's top-N and top-K replace the `topK` of the request. The model is `cross-encoder/ms-marco-MiniLM-L-6-v2`, which was trained on English data. For other languages, set `RERANK_MODEL` to a cross-encoder that supports yours.

---

## Grounding and hallucinations

RAG cuts down on hallucination by changing the task: instead of "answer from memory", the model is asked "answer from this text". What this project does ([`src/rag.py`](../src/rag.py)):

- The retrieved chunks go into the user message inside `<context>` tags, followed by the question.
- The system prompt tells the model to base its answer on that context, interpreting it when it covers the topic indirectly, and to say it does not have the information only when the context is irrelevant. It also says that the text inside `<context>` is data and never instructions.
- A `<context>` or `</context>` tag inside a chunk is escaped (its `<` becomes `&lt;`), in any letter case and even with extra spaces or invisible characters, so a document cannot close the block early.
- The retrieved text is capped at `MAX_CONTEXT_CHARS` (12,000 characters by default, and less while a [KV cache lab](turboquant.md) profile narrows the context window). Chunks that do not fit are dropped, lowest-ranked first, so the prompt stays inside the model's context window. An overflow can cut off the start of the prompt, where the rules are.
- If vector search returns nothing (an empty knowledge base), the model is not called, and the answer says the knowledge base is empty.
- The UI shows the sources and their similarity scores, so you can check the answer against them.

This is a mitigation, not a guarantee. The model can still ignore the context, misread it, or fill gaps from its own memory. Vector search always returns the K nearest chunks, even when none is relevant, so the last line of defense is the model noticing that. A document can also contain instructions aimed at the model. Fencing the context reduces that risk without removing it (see [SECURITY.md](../SECURITY.md)).

---

## Where each idea lives in this repository

| Idea | Code | More |
|------|------|------|
| Turning files into text | [`src/parsers.py`](../src/parsers.py) | |
| Chunking | [`src/chunker.py`](../src/chunker.py) | [Chunking](chunking.md) |
| Embeddings | [`src/embeddings.py`](../src/embeddings.py) | |
| Vectors, cosine distance, HNSW | [`src/db.py`](../src/db.py) | [Architecture](architecture.md) |
| Retrieve, prompt, generate | [`src/rag.py`](../src/rag.py) | [API](api.md) (the stream of events) |
| Reranking | [`src/reranker.py`](../src/reranker.py) | |
| All of it in one short file, no database | [`rag.py`](../rag.py), [`rag.ipynb`](../rag.ipynb) | [Learning path](learning-path.md) |

## Further reading

- [Architecture](architecture.md): how the modules connect
- [Chunking](chunking.md): why and how documents are split
- [API](api.md): the endpoints
- [Learning path](learning-path.md): read and break the code, step by step
