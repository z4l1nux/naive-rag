# Validation: how to verify the system still works

A checklist of smoke tests to validate the system after changes, dependency updates or a model swap.

---

## Prerequisites

```bash
ollama serve                          # Ollama running on the host
ollama pull embeddinggemma:latest     # embedding model present
ollama pull gemma4:latest             # generation model present
docker compose up --build -d          # API + Postgres up
```

Wait for the `Database ready.` log line before continuing.

---

## 1. API health

```bash
curl -s http://localhost:3001/api/documents | python3 -m json.tool
# Expected: [] (an empty array or the list of existing docs)
```

Any 2xx response confirms that FastAPI started, `init_db()` ran and the connection pool is active.

Note: since v0.3.0, `curl -s http://localhost:3001/api/health` also reports the status of the database and of Ollama (`ok` or `degraded`).

---

## 2. Text document ingestion

```bash
curl -s -X POST http://localhost:3001/api/documents \
  -H "Content-Type: application/json" \
  -d '{"content": "pgvector is a PostgreSQL extension for vector search."}' \
  | python3 -m json.tool
# Expected: object with id, content, created_at
```

Validates: `embed_documents()` → Ollama → `insert_document()` → pgvector.

---

## 3. File upload

```bash
# Create a test file
echo "RAG combines document retrieval with text generation by LLMs." > /tmp/test.txt

curl -s -X POST http://localhost:3001/api/upload \
  -F "file=@/tmp/test.txt" \
  -F "chunkSize=500" \
  -F "overlap=50" \
  | python3 -m json.tool
# Expected: {"source": "test.txt", "chunks": 1}
```

Validates: `validate_file()` → `extract_text()` → `chunk_text()` → `embed_documents()` → `replace_file_chunks()`.

---

## 4. File listing

```bash
curl -s http://localhost:3001/api/documents/files | python3 -m json.tool
# Expected: [{"source_file": "test.txt", "chunk_count": 1, "created_at": "..."}]
```

Validates: `list_files()` with `GROUP BY source_file`.

---

## 5. RAG query with streaming

```bash
curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "What is pgvector?", "topK": 3}'
# Expected: SSE lines starting with "data: "
# Sequence: tokens → sources → metrics
```

Check that:
- At least one `{"type": "token", ...}` event is emitted
- A `{"type": "sources", "sources": [...]}` event appears after the tokens
- A `{"type": "metrics", ...}` event is emitted (with either backend; before v0.3.0, only with the Ollama backend)

---

## 6. KV-cache lab (formerly "TurboQuant"): configuration and metrics

The endpoints keep the `/api/turboquant/*` paths.

```bash
# Check the initial state (off)
curl -s http://localhost:3001/api/turboquant/config
# Expected: {"enabled": false, "mode": "off"}

# Enable the standard profile (Profile A in the UI)
curl -s -X POST http://localhost:3001/api/turboquant/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "mode": "standard"}'
# Expected: {"enabled": true, "mode": "standard"}

# Make a query and check the metrics
curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "What is pgvector?"}' > /dev/null

curl -s http://localhost:3001/api/turboquant/metrics | python3 -m json.tool
# Expected: records with at least 1 entry, summary with data for "standard"

# Restore to off
curl -s -X POST http://localhost:3001/api/turboquant/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": false, "mode": "off"}'
```

---

## 7. Backend switching

```bash
curl -s http://localhost:3001/api/backend/config
# Expected: {"backend": "ollama", "llamacpp_host": "...", "llamacpp_model": "..."}

curl -s -X POST http://localhost:3001/api/backend/config \
  -H "Content-Type: application/json" \
  -d '{"backend": "llamacpp"}'
# Expected: {"backend": "llamacpp", ...}

# Query with the llamacpp backend (llama-server may be offline: check for a graceful error)
curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "test"}' | head -1
# Expected if the server is offline: data: {"type": "error", "message": "No llama.cpp server at <host>. Start llama-server before using this backend."}

# Restore to ollama
curl -s -X POST http://localhost:3001/api/backend/config \
  -H "Content-Type: application/json" \
  -d '{"backend": "ollama"}'
```

Note: before v0.3.0 the error message read `llama.cpp server nao encontrado em <host>. Inicie o servidor antes de usar este backend.`

---

## 8. Data removal

```bash
# Remove a file and its chunks
curl -s -X DELETE "http://localhost:3001/api/documents/files/test.txt"
# Expected: {"deleted": 1}

# Check that it is gone
curl -s http://localhost:3001/api/documents/files
# Expected: [] or a list without test.txt
```

---

## 9. Schema regression (halfvec)

Valid only when changing `EMBEDDING_DIM` to a value > 2000:

```bash
# In .env, set EMBEDDING_DIM=3072 (any value above 2000 uses halfvec)
# Then:
docker compose down -v   # deletes the Postgres volume
docker compose up --build -d
# Check that the created table uses halfvec(3072) and not vector(3072)
docker compose exec postgres psql -U raguser -d ragdb \
  -c "\d documents"
# Expected: embedding column of type halfvec(3072)
```

Note: since v0.3.0 the app refuses to start when `EMBEDDING_DIM` does not match an existing table, which is why the volume is wiped first.

---

## Cleanup after the tests

```bash
# Remove the test file (if it still exists)
curl -s -X DELETE "http://localhost:3001/api/documents/files/test.txt"

# Remove the standalone documents created in step 2
# List the ids first:
curl -s http://localhost:3001/api/documents | python3 -c "import sys,json; [print(d['id']) for d in json.load(sys.stdin)]"
# Then for each id:
curl -s -X DELETE http://localhost:3001/api/documents/<id>

# Or destroy the Postgres volume for a completely clean state:
# docker compose down -v && docker compose up -d
```

---

## 10. Security (shift-left)

Run locally before any PR that touches `src/` or the `Dockerfile`.

```bash
# SAST: Semgrep (0 blocking findings expected)
uv tool run semgrep --config auto src/ --text
# Expected: 0 blocking findings (the CI job runs: semgrep --config auto --severity=ERROR --error)

# SCA: pip-audit (0 known vulnerabilities expected)
uv tool run --python 3.12 pip-audit --requirement <(uv export --no-hashes --no-dev)
# Expected: "No known vulnerabilities found"

# Non-root container: check USER in the Dockerfile
grep -n "^USER" Dockerfile
# Expected: "USER app" (or another non-root user)

# No secrets in code
git log --all --format="%H" | head -20 | xargs -I{} git show {} -- "*.py" "*.yml" | \
  grep -iE "(password|secret|api_key|token)\s*=\s*['\"][^'\"]{8,}" | grep -v "test\|example\|placeholder"
# Expected: no lines
```

### Safe-behavior checks

```bash
# topK with no cap: check that very high values do not break the server
curl -s -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "test", "topK": 100}'
# Expected: HTTP 422, a validation error saying topK must be at most 20
# (before v0.3.0: a normal response with no crash; document it if it returns more than 20 chunks)

# Unsupported file type
curl -s -X POST http://localhost:3001/api/upload \
  -F "file=@/etc/passwd"
# Expected: HTTP 415 with {"detail": "Unsupported file type: .(none). Use one of: docx, md, pdf, txt"}
# (before v0.3.0: HTTP 400 with {"detail": "Tipo de arquivo nao suportado"})

# Path traversal through the filename (mitigated by the parser, not by the name)
echo "test" > /tmp/test.txt
curl -s -X POST http://localhost:3001/api/upload \
  -F "file=@/tmp/test.txt;filename=../../etc/test.txt"
# Expected: file processed normally, source_file saved as "test.txt" (base name only)
# (before v0.3.0: saved as "../../etc/test.txt")
# Note: no file is executed either way; the risk was limited to a name saved in the database
```

---

## Failure indicators

| Symptom | Probable cause |
|---------|----------------|
| `curl /api/documents` returns 500 | Postgres did not initialize or `DATABASE_URL` is wrong |
| Embedding fails (HTTP 503 or 502 mentioning Ollama) | Ollama is not running or the model has not been pulled |
| The SSE query returns `{"type":"error","message":"..."}` | The Ollama model is not available |
| Upload returns `{"detail": "Unsupported file type: ..."}` (HTTP 415) | Extension outside `{pdf, docx, md, txt}` |
| Upload returns 500 | `pypdf` or `python-docx` not installed (`uv sync`) |
| KV-cache lab metrics empty after a query | The query failed or the knowledge base was empty (the pipeline returns before generating, so no `metrics` event is sent) |
