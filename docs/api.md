# API reference

This page describes the HTTP API of naive-rag 0.3.0. `GET /api/health` reports the version that is running. The base URL is `http://localhost:3001`, the port the Docker setup publishes. If you start `uvicorn` yourself, use the port you gave it with `--port`.

The API is JSON over HTTP, plus one streaming endpoint, `POST /api/query`, which answers with Server-Sent Events.

**There is no authentication, no rate limiting and no multi-tenancy.** Every client reads and changes the same knowledge base and the same settings. Keep the port on your own machine, or put a reverse proxy that authenticates in front of it. See [SECURITY.md](../SECURITY.md) and [Using naive-rag as a starting point](using-as-a-template.md).

---

## Endpoints at a glance

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/health` | Check the database and Ollama |
| `POST` | `/api/documents` | Add a text document |
| `GET` | `/api/documents` | List free-text documents |
| `DELETE` | `/api/documents/{id}` | Delete one document |
| `POST` | `/api/upload` | Import a file |
| `GET` | `/api/documents/files` | List imported files |
| `DELETE` | `/api/documents/files/{filename}` | Delete every chunk of a file |
| `POST` | `/api/query` | Ask a question; the answer streams as Server-Sent Events |
| `GET`, `POST` | `/api/reranker/config` | Read or change the reranker settings |
| `GET` | `/api/reranker/metrics` | Reranker history |
| `GET`, `POST` | `/api/turboquant/config` | Read or change the KV cache lab profile |
| `GET` | `/api/turboquant/metrics` | KV cache lab history |
| `GET`, `POST` | `/api/backend/config` | Read or change the generation backend |
| `GET` | `/docs`, `/redoc`, `/openapi.json` | Interactive documentation and the OpenAPI schema |

The web UI is served from `/`.

---

## Conventions

### Requests and responses

- JSON bodies need the header `Content-Type: application/json`. The exception is `POST /api/upload`, which uses `multipart/form-data`.
- Responses are UTF-8 JSON, except the stream from `POST /api/query` and the empty `204` from `DELETE /api/documents/{id}`.
- Field names are not uniform, so copy them as shown: `topK` and `chunkSize` are camelCase, while `top_n` and `top_k` in the reranker settings are snake_case.
- NUL characters and lone surrogates are removed from the text you send, from file names and from text extracted from files, because the database cannot store them. Everything else is kept as it is.
- Request bodies have a size limit: 256 KB for the JSON endpoints, and `MAX_FILE_SIZE_MB` plus 1 MB for `/api/upload`. A request that announces a larger body, or sends more than that, is refused with `413`. See [Limits](#limits).
- List endpoints return every record. There is no pagination.
- The app sends no CORS headers. A web page served from another origin cannot call the API from a browser. Call it from a server, or serve your front end from the same origin, as the bundled UI does.
- The curl examples use bash quoting and work on Linux, macOS and Git Bash. In Windows PowerShell, `curl` is an alias for `Invoke-WebRequest`, so run them from Git Bash or WSL.

### Errors

Errors come in three shapes.

**1. Errors the app raises** carry a string:

```json
{ "detail": "Document not found." }
```

**2. Validation errors** come from FastAPI and Pydantic. The status is `422` and `detail` is a list. `loc` says where the problem is, `msg` explains it and `type` names the rule that failed:

```json
{
  "detail": [
    {
      "loc": ["body", "topK"],
      "msg": "Input should be less than or equal to 20",
      "type": "less_than_equal"
    }
  ]
}
```

The app deliberately leaves out the `input` and `ctx` fields that FastAPI adds by default. The default body repeats whatever the client sent, which can be large, and which can be text that cannot be encoded back (a lone surrogate in a JSON string). Echoing that made the 422 itself fail with a 500.

**3. Unexpected failures** return `500` with the plain text body `Internal Server Error`. The details are in the server log.

A streaming answer is different. Once `POST /api/query` has started, the HTTP status is already `200`, so a failure arrives as an `error` event inside the stream.

| Status | Meaning here |
|--------|--------------|
| `200` | Success. A streaming answer also returns `200` when a failure follows as an `error` event |
| `201` | Document created |
| `204` | Deleted; no body |
| `400` | Upload: the file part has no usable name |
| `404` | Document or file not found |
| `413` | The request body is over the size limit, or an upload is too large or produces too many chunks |
| `415` | Upload has an unsupported file extension |
| `422` | The request was rejected: a validation error (a list) or a rule the app checks itself (a string) |
| `502` | Ollama answered with an error (a model that is not pulled, embeddings of the wrong size), or did not answer within `BACKEND_TIMEOUT_SECONDS` |
| `503` | Ollama is unreachable (`/api/documents`, `/api/upload`), or the database is down (`/api/health`) |
| `500` | Unexpected failure |

### Interactive documentation

FastAPI generates interactive documentation from the code:

| URL | What it is |
|-----|------------|
| `/docs` | Swagger UI. Browse every endpoint and call it with "Try it out", including file uploads |
| `/redoc` | The same schema in ReDoc |
| `/openapi.json` | The OpenAPI schema, for client generators |

These pages always match the code. They show request bodies and their validation rules, but not the shape of the responses (the handlers return plain objects) or the events of the stream. This page covers those.

Swagger UI and ReDoc load their JavaScript and CSS from a public CDN, so the page needs internet access in your browser. The app itself does not. To watch `POST /api/query` stream, use `curl -N` or the web UI; Swagger UI suits the JSON endpoints better.

---

## Health

### `GET /api/health`

Checks what the app depends on. Docker's healthcheck calls it, and so does the UI, to show its status banner.

- The database is checked with a trivial query, and the check waits at most 3 seconds for a pooled connection. If PostgreSQL disappears while the app is running, the answer is `503` after about that long, not after the pool's own 30 second wait.
- Ollama is checked by listing its models, with a 3 second timeout. The embedding model (`EMBED_MODEL`) is always required. The text model (`TEXT_MODEL`) is required only while the Ollama backend is selected. A model name without a tag means `:latest`.
- llama-server is **not** checked. If it is down, you find out when you ask a question (an `error` event).

The status is `503` only when the database is down. An unreachable Ollama or a missing model returns `200` with `"status": "degraded"`, so a container is not restarted for something you have to start yourself.

**Response `200`**

```json
{
  "status": "ok",
  "version": "0.3.0",
  "database": { "ok": true },
  "ollama": {
    "ok": true,
    "host": "http://127.0.0.1:11434",
    "missing_models": [],
    "message": null
  }
}
```

| Field | Type | Meaning |
|-------|------|---------|
| `status` | string | `ok` when the database and Ollama are fine, otherwise `degraded` |
| `version` | string | The application version |
| `database.ok` | boolean | The database answered |
| `ollama.ok` | boolean | Ollama is reachable and every required model is pulled |
| `ollama.host` | string | The Ollama address the app uses (`OLLAMA_HOST`), without any `user:password@` part |
| `ollama.missing_models` | array of strings | Required models that are not pulled |
| `ollama.message` | string or null | What to do, when `ok` is false |

With a model missing, `ollama.ok` is `false`, `missing_models` lists it (for example `["gemma4:latest"]`) and `message` is `Missing models. Run: ollama pull gemma4:latest`. With Ollama unreachable, `missing_models` is empty and `message` is ``Cannot reach Ollama at <host>. Is it running? Start it with `ollama serve`.`` With the database down, the status is `503`, `database` is `{"ok": false}` and `status` is `degraded`.

```bash
curl http://localhost:3001/api/health

# only the status code
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:3001/api/health
```

---

## Documents

A free-text document is one chunk with one embedding. Files are different: see [Files](#files).

### `POST /api/documents`

Adds a text document. The whole text is embedded as a single vector, so it is limited to `MAX_DOCUMENT_CHARS` characters (8000 by default). To index longer text, import it as a file.

**Body `application/json`**

| Field | Type | Required | Rules |
|-------|------|----------|-------|
| `content` | string | yes | Not blank; at most `MAX_DOCUMENT_CHARS` characters, counted before trimming. Leading and trailing whitespace is trimmed before it is stored |

**Response `201`**

```json
{
  "id": 2,
  "content": "HNSW is a graph index for approximate nearest neighbor search.",
  "source_file": null,
  "chunk_index": null,
  "created_at": "2026-12-09T18:20:31.123456+00:00"
}
```

`created_at` is an ISO 8601 timestamp.

**Errors**

| Status | When |
|--------|------|
| `422` | `content` is missing, blank, too long or not a string |
| `503` | Ollama is unreachable. `detail` says how to start it |
| `502` | Ollama returned an error (for example the embedding model is not pulled), did not answer within `BACKEND_TIMEOUT_SECONDS`, or returned vectors whose size does not match `EMBEDDING_DIM` |

```bash
curl -X POST http://localhost:3001/api/documents \
  -H "Content-Type: application/json" \
  -d '{"content": "HNSW is a graph index for approximate nearest neighbor search."}'
```

### `GET /api/documents`

Returns the free-text documents only (the ones with no `source_file`), newest first. Chunks of imported files are summarized by `GET /api/documents/files`.

**Response `200`**: an array of objects shaped like the `POST` response above.

```bash
curl http://localhost:3001/api/documents
```

### `DELETE /api/documents/{id}`

Deletes one free-text document by its integer id.

**Response `204`**: no body.

**Errors**

| Status | When |
|--------|------|
| `404` | No free-text document has that id: `{"detail": "Document not found."}` |
| `422` | `id` is not an integer |

Only free-text documents can be deleted this way. The id of a chunk that belongs to an imported file also gives `404`, because removing a single chunk would leave the file half there. To remove a whole file, use `DELETE /api/documents/files/{filename}`.

```bash
curl -X DELETE http://localhost:3001/api/documents/2
```

---

## Files

### `POST /api/upload`

Imports a file: extract the text, split it into chunks, embed them and store them. Everything is embedded before anything is written, so a failure leaves the knowledge base unchanged. Importing a file with the same name replaces its previous chunks, in one transaction. It does not duplicate them, and two uploads of the same file at the same moment take turns.

**Body `multipart/form-data`**

| Field | Type | Required | Default | Rules |
|-------|------|----------|---------|-------|
| `file` | file | yes | | `.pdf`, `.docx`, `.md` or `.txt`; at most `MAX_FILE_SIZE_MB` (20 MB by default) |
| `chunkSize` | integer | no | `1000` | 100 to 8000 characters |
| `overlap` | integer | no | `150` | 0 to 4000 characters, and at most half of `chunkSize` |

```bash
curl -X POST http://localhost:3001/api/upload \
  -F "file=@/path/to/document.pdf" \
  -F "chunkSize=800" \
  -F "overlap=100"
```

**Response `200`**

```json
{ "source": "document.pdf", "chunks": 23 }
```

`source` is the cleaned file name. It is the key for `DELETE /api/documents/files/{filename}`.

**Errors**, in the order the checks run

| Status | When |
|--------|------|
| `413` | The request body is larger than `MAX_FILE_SIZE_MB` plus 1 MB for the multipart overhead. It is refused before the rest runs: `The request body exceeds the 21504 KB limit for this endpoint.` (the number is for the default 20 MB) |
| `422` | `file` is missing, or `chunkSize` or `overlap` is not an integer or is out of range (a list, as above) |
| `400` | The file part has no usable name: `No file was sent.` |
| `415` | The extension is not supported: `Unsupported file type: .exe. Use one of: docx, md, pdf, txt` |
| `422` | `overlap` is more than half of `chunkSize`: `overlap must be at most half of chunkSize.` |
| `413` | The file is larger than `MAX_FILE_SIZE_MB`: `The file exceeds the 20 MB limit.` |
| `422` | The text cannot be extracted: not valid UTF-8 (`.md`, `.txt`); a corrupted, unsupported or password-protected PDF; a corrupted `.docx`, or one that is too big once unpacked (see [Limits](#limits)) |
| `413` | The text is longer than `MAX_CHUNKS_PER_FILE` chunks of `chunkSize` characters can hold. `detail` suggests a larger chunk size or splitting the file |
| `422` | No text was found: an empty file, or a scanned PDF (OCR is not supported) |
| `413` | The file produces more than `MAX_CHUNKS_PER_FILE` chunks (the overlap makes chunks repeat text). Same advice |
| `503` | Ollama is unreachable |
| `502` | Ollama returned an error, did not answer within `BACKEND_TIMEOUT_SECONDS`, or returned vectors of the wrong size |

Notes:

- The type is decided by the extension (case-insensitive), not by the content.
- The name is reduced to its last path component (`../../x.txt` and `C:\dir\x.txt` both become `x.txt`) and control characters are removed. A name longer than 255 characters loses the end of its stem, not its extension.
- PDF: the text of each page. A PDF that opens with an empty password is decrypted; one that needs a real password is rejected. DOCX: paragraphs and table rows (cells joined with ` | `). MD and TXT: UTF-8 text; a BOM is accepted.
- `chunkSize` and `overlap` are counted in characters. See [Chunking](chunking.md). The web UI offers a narrower range than the API accepts: chunk size 200 to 4000, and overlap 0 to 500 but never more than half of the chunk size you typed (the field's maximum follows the chunk size).

### `GET /api/documents/files`

Lists the imported files with their chunk counts, newest first.

**Response `200`**

```json
[
  {
    "source_file": "annual-report.pdf",
    "chunk_count": 47,
    "created_at": "2026-12-09T18:30:02.481516+00:00"
  },
  {
    "source_file": "manual.docx",
    "chunk_count": 12,
    "created_at": "2026-12-09T17:02:44.907215+00:00"
  }
]
```

`created_at` is the time of the file's most recent chunk.

```bash
curl http://localhost:3001/api/documents/files
```

### `DELETE /api/documents/files/{filename}`

Deletes every chunk of an imported file. URL-encode the name if it has spaces or special characters.

**Response `200`**

```json
{ "deleted": 47 }
```

**Errors**

| Status | When |
|--------|------|
| `404` | No file has that name: `{"detail": "File not found."}` |

```bash
curl -X DELETE "http://localhost:3001/api/documents/files/annual%20report.pdf"
```

---

## Query

### `POST /api/query`

Runs the RAG pipeline: embed the question, retrieve chunks with vector search, optionally rerank them, build the prompt and stream the model's answer.

**Body `application/json`**

| Field | Type | Required | Default | Rules |
|-------|------|----------|---------|-------|
| `question` | string | yes | | Not blank; at most `MAX_QUESTION_CHARS` characters (4000 by default) |
| `topK` | integer | no | `3` | 1 to 20. How many chunks go into the prompt |

While the reranker is enabled, `topK` is ignored. Vector search fetches the reranker's `top_n` candidates, and the best `top_k` of them reach the model. See [Reranker](#reranker).

The retrieved text in the prompt is also capped at `MAX_CONTEXT_CHARS` characters (12,000 by default, about 3,000 tokens), or less while a [KV cache lab](turboquant.md) profile narrows the model's window: the limit is then at most twice that window's `num_ctx`. When the chunks do not fit, the lowest-ranked ones are dropped, so fewer than `topK` chunks can reach the model. This is not an error.

**Response `200`**

```
Content-Type: text/event-stream; charset=utf-8
Cache-Control: no-cache
Connection: keep-alive
X-Accel-Buffering: no
```

`X-Accel-Buffering: no` tells nginx not to buffer the stream. If another proxy sits in front of the app, turn response buffering off for this path.

Each event is one line, `data: <json>`, followed by a blank line. The JSON has a `type` field, and non-ASCII characters appear as they are, not as `\u` escapes. There are no `event:` or `id:` lines, and no final "done" event: the response simply ends after the last event. Because the request is a `POST`, the browser's `EventSource` cannot be used. Read the body with `fetch`, as in the example below.

**Errors before the stream starts**

| Status | When |
|--------|------|
| `422` | `question` is missing, blank or too long, or `topK` is not an integer from 1 to 20 |
| `413` | The request body is larger than 256 KB |

Everything else, such as Ollama being down, is reported by an `error` event.

#### Events

**`token`** is one piece of the answer, usually a word or part of one. Join the pieces in order to get the answer.

| Field | Type | Meaning |
|-------|------|---------|
| `content` | string | The text of this piece |

**`sources`** is sent once, after the last token. It lists the chunks that went into the prompt. A chunk dropped because of `MAX_CONTEXT_CHARS` is not listed, since it was not sent. If the best chunk alone is over that limit, it is cut to fit and `content` shows the cut text.

| Field | Type | Meaning |
|-------|------|---------|
| `sources` | array | The chunks, as below |
| `sources[].id` | integer | Row id of the chunk |
| `sources[].content` | string | The chunk text |
| `sources[].source_file` | string or null | The file the chunk came from; `null` for a free-text document |
| `sources[].similarity` | number | Cosine similarity to the question (1 minus the cosine distance), rounded to 4 decimals |

Without the reranker the sources are in vector-search order, best first. With it they are in reranker order, so the similarities need not be descending.

**`reranker`** is sent after `sources`, only when the reranker is enabled and found candidates.

| Field | Type | Meaning |
|-------|------|---------|
| `record` | object | This question's reranking, as below |
| `summary` | object | `count`, `avg_latency_ms` and `avg_rank_improvement` over the history (up to 50 records) |

| `record` field | Type | Meaning |
|----------------|------|---------|
| `ts` | number | Unix time in seconds |
| `n_candidates` | integer | Chunks scored: the reranker's `top_n`, or fewer if the knowledge base is smaller |
| `n_selected` | integer | Chunks kept: the reranker's `top_k`, or all of them if there were fewer candidates. The `MAX_CONTEXT_CHARS` cut comes afterwards, so `sources` can hold fewer |
| `latency_ms` | number | Time spent scoring |
| `scores` | array of numbers | One cross-encoder score per candidate, in vector-search order. Higher means more relevant; the scale depends on the model |
| `rank_changes` | array | One entry per kept chunk: `id`, `from` (0-based position in the vector-search order) and `to` (0-based position after reranking) |

`avg_rank_improvement` is the mean of `from` minus `to` over every kept chunk in the history. A positive value means chunks moved up. The question text is deliberately not part of the record.

**`metrics`** is sent last, after the answer is complete. It is the KV cache lab's record for this answer.

| Field | Type | Meaning |
|-------|------|---------|
| `record` | object | The measurements and estimates, as below |
| `summary` | object | Averages per profile, with the keys `off`, `standard` and `aggressive`. Each is `null` or an object with `count`, `avg_total_ms`, `avg_tokens_per_sec`, `avg_memory_reduction`, `avg_kv_bytes` and `avg_kv_bytes_fp16` |

| `record` field | Type | Meaning |
|----------------|------|---------|
| `ts` | number | Unix time in seconds |
| `mode` | string | The profile active when the question was asked: `off`, `standard` or `aggressive`. Answers from the llama.cpp backend are always recorded as `off`, because the profiles only tune Ollama requests |
| `prompt_tokens`, `gen_tokens`, `total_tokens` | integer | Prompt tokens, generated tokens and their sum, as the server reports them |
| `total_ms`, `load_ms`, `prompt_eval_ms`, `eval_ms` | number | Total time, model load time, prompt processing time and generation time, in milliseconds |
| `tokens_per_sec` | number | `gen_tokens` per second of generation time; `0` when that time is unknown |
| `kv_cache_type` | string | The `KV_CACHE_TYPE` setting: `f16`, `q8_0` or `q4_0` |
| `kv_bytes` | integer | **Estimated** KV cache size for `total_tokens` at `kv_cache_type` |
| `kv_bytes_fp16` | integer | The same estimate at f16 |
| `memory_reduction` | number | The saving against f16, in percent. `0.0` when `kv_cache_type` is `f16` |
| `whatif_kv_bytes` | object | The estimate at each precision, with the keys `f16`, `q8_0`, `q4_0` and `tq35` (3.5 bits per value, a what-if only) |

The timings are measured; the `kv_*`, `memory_reduction` and `whatif_kv_bytes` fields are calculated. See [KV cache lab](turboquant.md). No `metrics` event is sent when the server reports no statistics.

**`error`** ends the stream.

| Field | Type | Meaning |
|-------|------|---------|
| `message` | string | What went wrong, in words you can act on |

| Typical `message` | Cause |
|-------------------|-------|
| ``Cannot reach Ollama at <host>. Is it running? Start it with `ollama serve`.`` | Ollama is down, or did not accept the connection within 5 seconds |
| `Ollama did not answer within <N> s. A large model can take a while to load: try again, or raise BACKEND_TIMEOUT_SECONDS.` | Ollama sent no data for `BACKEND_TIMEOUT_SECONDS` |
| ``Ollama could not embed with '<model>': ... If the model is missing, run `ollama pull <model>`.`` | A problem with the embedding model. The text model gets the same message with "generate" |
| `'<model>' returns N-dimensional vectors but EMBEDDING_DIM=M. ...` | `EMBEDDING_DIM` does not match the embedding model |
| `The connection to Ollama failed (<error type>).` or `The connection to llama.cpp failed (<error type>).` | The connection dropped half-way |
| `No llama.cpp server at <host>. Start llama-server before using this backend.` | The llama.cpp backend is selected and llama-server is down |
| `The llama.cpp server did not answer within <N> s.` | llama-server sent no data for `BACKEND_TIMEOUT_SECONDS` |
| `The llama.cpp server is busy or still loading its model: try again in a moment.` | llama-server answered HTTP 503 |
| `The llama.cpp server rejected the request. The prompt may be longer than its context size (llama-server --ctx-size); lower MAX_CONTEXT_CHARS or the number of chunks.` | llama-server answered HTTP 400 |
| `The llama.cpp server answered HTTP <status>. See the application log for details.` | Any other error status. What the server said goes to the log, not to the client |
| `The reranking model '<model>' could not be loaded (<error type>). ...` | The reranker is on and its model failed to load, for example without internet access on first use. See [Reranker](#reranker) |
| `Something went wrong while answering. See the server logs.` | Anything else. The details are only in the log |

#### Order of events

- **Normal answer:** `token` (many), `sources`, then `reranker` if the reranker is on, then `metrics`.
- **Empty knowledge base:** one `token` with the notice "No documents found in the knowledge base. Add some text or import a file first.", then `sources` with an empty list. There is no `reranker` or `metrics` event, and the model is not called.
- **Failure:** `error` is the last event. Tokens may come before it, if generation fails half-way. No `sources` or `metrics` event follows an error.

#### Example stream

This question was asked with the reranker on (`top_n` 5, `top_k` 3). Each event is a single line in the real stream, and the example stands for a longer answer.

```
data: {"type": "token", "content": "HNSW"}

data: {"type": "token", "content": " is"}

data: {"type": "token", "content": " a"}

data: {"type": "token", "content": " graph-based"}

... one token event for each remaining piece of the answer ...

data: {"type": "sources", "sources": [{"id": 7, "content": "HNSW builds a layered graph of vectors, so a search can hop toward the nearest neighbors.", "source_file": null, "similarity": 0.8123}, {"id": 12, "content": "Approximate nearest neighbor indexes trade a little recall for much faster search.", "source_file": "vector-search.pdf", "similarity": 0.8341}, {"id": 19, "content": "pgvector supports HNSW and IVFFlat indexes.", "source_file": "vector-search.pdf", "similarity": 0.7406}]}

data: {"type": "reranker", "record": {"ts": 1796840431.318, "n_candidates": 5, "n_selected": 3, "latency_ms": 187.4, "scores": [4.1, 7.9, -2.3, -5.6, 1.2], "rank_changes": [{"id": 7, "from": 1, "to": 0}, {"id": 12, "from": 0, "to": 1}, {"id": 19, "from": 4, "to": 2}]}, "summary": {"count": 1, "avg_latency_ms": 187.4, "avg_rank_improvement": 0.67}}

data: {"type": "metrics", "record": {"ts": 1796840436.121, "mode": "off", "prompt_tokens": 612, "gen_tokens": 64, "total_tokens": 676, "total_ms": 4381.6, "load_ms": 38.2, "prompt_eval_ms": 1103.5, "eval_ms": 3187.9, "tokens_per_sec": 20.08, "kv_cache_type": "f16", "kv_bytes": 265814016, "kv_bytes_fp16": 265814016, "memory_reduction": 0.0, "whatif_kv_bytes": {"f16": 265814016, "q8_0": 141213696, "q4_0": 74760192, "tq35": 58146816}}, "summary": {"off": {"count": 1, "avg_total_ms": 4381.6, "avg_tokens_per_sec": 20.08, "avg_memory_reduction": 0.0, "avg_kv_bytes": 265814016.0, "avg_kv_bytes_fp16": 265814016.0}, "standard": null, "aggressive": null}}
```

Here the reranker promoted chunk 19 from fifth place to third and dropped chunks 31 and 4. The `kv_bytes` figure assumes the default `KV_CACHE_TYPE=f16`, which is why `memory_reduction` is `0.0`.

#### Reading the stream with curl

```bash
curl -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "What is HNSW?", "topK": 3}'
```

`-N` turns off curl's output buffering, so you see events as they arrive.

#### Reading the stream in JavaScript

```javascript
const res = await fetch("/api/query", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ question: "What is RAG?", topK: 3 }),
});

if (!res.ok) {
  // Rejected before streaming started: the body is {"detail": ...}
  throw new Error(JSON.stringify((await res.json()).detail));
}

const reader = res.body.getReader();
const decoder = new TextDecoder();
let buffer = "";

while (true) {
  const { done, value } = await reader.read();
  if (done) break;

  buffer += decoder.decode(value, { stream: true });
  const lines = buffer.split("\n");
  buffer = lines.pop(); // keep the incomplete line for the next read

  for (const line of lines) {
    if (!line.startsWith("data: ")) continue;
    const event = JSON.parse(line.slice(6));

    if (event.type === "token")    console.log(event.content);
    if (event.type === "sources")  console.log("Sources:", event.sources);
    if (event.type === "reranker") console.log("Reranker:", event.record);
    if (event.type === "metrics")  console.log("Metrics:", event.record);
    if (event.type === "error")    console.error(event.message);
  }
}
```

---

## Settings

The reranker, the generation backend and the KV cache lab profile are process-wide switches kept in memory. Every client shares them, they reset when the app restarts, and when you run several worker processes each one has its own copy.

### Reranker

When the reranker is on, vector search fetches `top_n` candidates, a cross-encoder (`RERANK_MODEL`, by default `cross-encoder/ms-marco-MiniLM-L-6-v2`) scores each question and chunk pair, and the best `top_k` go to the model. When it is off, vector search fetches the request's `topK` chunks and uses them as they are.

It needs the optional `rerank` extra (`uv sync --extra rerank`). The Docker image includes it unless it was built with `WITH_RERANK=0`.

#### `GET /api/reranker/config`

**Response `200`**

```json
{
  "enabled": false,
  "top_n": 10,
  "top_k": 3,
  "model": "cross-encoder/ms-marco-MiniLM-L-6-v2",
  "available": true,
  "loaded": false,
  "loading": false,
  "error": null
}
```

| Field | Type | Meaning |
|-------|------|---------|
| `enabled` | boolean | Reranking is on |
| `top_n` | integer | Candidates fetched by vector search |
| `top_k` | integer | Chunks kept for the prompt |
| `model` | string | The cross-encoder in use |
| `available` | boolean | The `rerank` extra is installed |
| `loaded` | boolean | The model is in memory |
| `loading` | boolean | The model is being downloaded or loaded right now |
| `error` | string or null | Why the last load failed, for example a failed download. The failure is remembered: until a new attempt starts, questions fail at once with this message instead of trying the download again |

#### `POST /api/reranker/config`

**Body `application/json`**

| Field | Type | Required | Default | Rules |
|-------|------|----------|---------|-------|
| `enabled` | boolean | yes | | Turns the reranker on or off |
| `top_n` | integer | no | `10` | 2 to 50, and greater than `top_k` |
| `top_k` | integer | no | `3` | 1 to 20 |

Fields you leave out go back to their defaults. They do not keep their current values.

**Response `200`**: the same object as `GET /api/reranker/config`.

The first time you enable the reranker, the model (about 85 MB) is downloaded in the background. The `POST` returns at once, and its response already shows `loading: true`. Poll `GET /api/reranker/config` until `loaded` is `true` or `error` is set. A question asked before the model is ready waits for it.

Every `POST` with `enabled: true` starts a new attempt when the model is neither loaded nor loading, and clears `error`. That is how you retry after a failure. The web UI does the same when you switch the reranker off and on again.

**Errors**

| Status | When |
|--------|------|
| `422` | A field is missing or out of range, or `top_n` is not greater than `top_k` (`top_n must be greater than top_k`). `detail` is a list |
| `422` | `enabled` is `true` but the extra is not installed: `Reranking needs the optional dependencies: uv sync --extra rerank`. `detail` is a string. Turning the reranker off never needs the extra |

```bash
curl -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "top_n": 10, "top_k": 3}'
```

#### `GET /api/reranker/metrics`

Returns the last 50 reranking records and a summary.

```json
{
  "records": [
    {
      "ts": 1796840431.318,
      "n_candidates": 5,
      "n_selected": 3,
      "latency_ms": 187.4,
      "scores": [4.1, 7.9, -2.3, -5.6, 1.2],
      "rank_changes": [
        { "id": 7, "from": 1, "to": 0 },
        { "id": 12, "from": 0, "to": 1 },
        { "id": 19, "from": 4, "to": 2 }
      ]
    }
  ],
  "summary": { "count": 1, "avg_latency_ms": 187.4, "avg_rank_improvement": 0.67 }
}
```

The fields are those of the `reranker` event. The records do not contain the questions, because this endpoint has no authentication and must not leak what people ask. With no records yet, the response is `{"records": [], "summary": {}}`.

### Generation backend

Chooses which engine writes the answer: `ollama` (the default) or `llamacpp`, an OpenAI-compatible `llama-server`. Embeddings always come from Ollama.

#### `GET /api/backend/config`

**Response `200`**

```json
{
  "backend": "ollama",
  "llamacpp_host": "http://127.0.0.1:8080",
  "llamacpp_model": "gemma-3-12b"
}
```

`llamacpp_host` and `llamacpp_model` come from `LLAMACPP_HOST` and `LLAMACPP_MODEL`. They are read-only here, and a `user:password@` part is left out of the host.

#### `POST /api/backend/config`

**Body `application/json`**

| Field | Type | Required | Rules |
|-------|------|----------|-------|
| `backend` | string | yes | `"ollama"` or `"llamacpp"` |

**Response `200`**: the same object as `GET /api/backend/config`.

**Errors**

| Status | When |
|--------|------|
| `422` | `backend` is missing or is not one of the two values |

The call does not check that llama-server is reachable.

```bash
curl -X POST http://localhost:3001/api/backend/config \
  -H "Content-Type: application/json" \
  -d '{"backend": "llamacpp"}'
```

### KV cache lab

The panel was previously called TurboQuant, and its paths keep that name. The profiles only change the `num_ctx` and `num_batch` options of Ollama requests. They do not quantize the KV cache. See [KV cache lab](turboquant.md).

#### `GET /api/turboquant/config`

**Response `200`**

```json
{ "enabled": false, "mode": "off" }
```

#### `POST /api/turboquant/config`

**Body `application/json`**

| Field | Type | Required | Rules |
|-------|------|----------|-------|
| `enabled` | boolean | yes | Turns the lab on or off |
| `mode` | string | yes | `"off"`, `"standard"` (Profile A: `num_ctx=4096`, `num_batch=256`) or `"aggressive"` (Profile B: `num_ctx=4096`, `num_batch=512`) |

**Response `200`**: the new state, for example `{"enabled": true, "mode": "standard"}`. When `enabled` is `false`, the mode is stored and returned as `"off"`.

**Errors**

| Status | When |
|--------|------|
| `422` | A field is missing, or `mode` is not one of the three values |

```bash
curl -X POST http://localhost:3001/api/turboquant/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "mode": "aggressive"}'
```

#### `GET /api/turboquant/metrics`

Returns the last 50 records and the per-profile averages.

```json
{
  "records": [ { "...": "one record per answer, with the fields of the metrics event" } ],
  "summary": {
    "off": { "count": 1, "avg_total_ms": 4381.6, "avg_tokens_per_sec": 20.08,
             "avg_memory_reduction": 0.0, "avg_kv_bytes": 265814016.0,
             "avg_kv_bytes_fp16": 265814016.0 },
    "standard": null,
    "aggressive": null
  }
}
```

The records have the fields of the `record` in the `metrics` event. The 50 records are shared by all profiles, and the averages are computed from them per profile. A profile with no record among them is `null`. The web UI does not call this endpoint; it draws its charts from the `metrics` events.

---

## Limits

**Configurable with environment variables.** They are read once at start-up, and each one must be an integer: anything else stops the app at start-up. See `.env.example`.

| Variable | Default | What it limits |
|----------|---------|----------------|
| `MAX_FILE_SIZE_MB` | `20` | Size of an uploaded file (`413`) |
| `MAX_CHUNKS_PER_FILE` | `5000` | Chunks one file may produce (`413`) |
| `MAX_DOCUMENT_CHARS` | `8000` | Characters in a free-text document (`422`) |
| `MAX_QUESTION_CHARS` | `4000` | Characters in a question (`422`) |
| `MAX_CONTEXT_CHARS` | `12000` | Retrieved text in one prompt, about 3,000 tokens. Chunks beyond it are dropped, lowest-ranked first (the best chunk is always kept, and cut if it alone is over). Nothing is rejected |
| `BACKEND_TIMEOUT_SECONDS` | `300` | How long the app waits for Ollama or llama-server between two network reads, before it gives up. The minimum is 5. A model that is still loading counts as waiting |
| `EMBED_BATCH_SIZE` | `32` | Chunks sent to Ollama per embedding request. This is a performance setting; it never rejects a request |

**Fixed in the code.** Changing them means editing the code.

| Limit | Value |
|-------|-------|
| `topK` in a query, and the reranker's `top_k` | 1 to 20 |
| The reranker's `top_n` | 2 to 50, and greater than `top_k` |
| `chunkSize` | 100 to 8000 characters |
| `overlap` | 0 to 4000 characters, and at most half of `chunkSize` |
| A `.docx` that is too big once unpacked | Rejected (`422`) above 100 MB of unpacked data, 5,000 archive entries or 1,000,000 XML tags |
| Files parsed and chunked at the same time | 2. Further uploads wait their turn |
| File name length | 255 characters (a longer name loses the end of its stem and keeps its extension) |
| History kept in memory | 50 records for the reranker and 50 for the KV cache lab |
| Request body size | 256 KB for the JSON endpoints, and `MAX_FILE_SIZE_MB` plus 1 MB for `/api/upload`. A larger body gets `413` |
| Time allowed to connect to Ollama or llama-server | 5 seconds |
| Ollama availability check in `/api/health` | 3 seconds |

**Not limited.** Authentication and rate limiting do not exist. Nothing caps the number of documents or the total size of the knowledge base. If you expose the app, set rate limits in the reverse proxy in front of it.
