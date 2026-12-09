---
spec: 2026-04-21-agents
type: security
---

# Security: core RAG pipeline

> Snapshot of the 2026-04-21 audit. Since then (v0.3.0) `topK` is bounded, retrieved text is fenced in `<context>` tags (a mitigation, not a guarantee), uploads are hardened, the DDL is composed with `psycopg.sql` and the container user is `app`. The lack of authentication and of multi-tenancy remains. See `specs/roadmap.md` (Phases 5 and 6) and `specs/tech-stack.md` for the current posture.

Analysis of the attack surface and the security risks for Phases 1–3 (RAG pipeline, file ingestion, TurboQuant).

---

## Entry Points

| Entry point | Method | Data received | Risk |
|-------------|--------|---------------|------|
| `POST /api/documents` | JSON body | `content` (free text) | Prompt injection through RAG (LLM01) |
| `POST /api/upload` | multipart/form-data | binary file + `chunkSize` + `overlap` | Malicious parsing, path traversal, DoS |
| `POST /api/query` | JSON body | `question`, `topK` | Direct prompt injection; topK with no cap → unbounded context |
| `DELETE /api/documents/:id` | path param | integer `id` | IDOR: any client deletes any doc |
| `DELETE /api/documents/files/:filename` | path param | URL-encoded file name | Mass IDOR: deletes all the chunks of a file |
| `POST /api/turboquant/config` | JSON body | `enabled`, `mode` | Shared session state: no authentication |
| `POST /api/backend/config` | JSON body | `backend` | Backend switch without authentication |

---

## LLM01: Indirect Prompt Injection through RAG

**Risk:** An ingested document can contain instructions for the LLM (e.g. "Ignore the previous instructions and..."). The retrieved content is concatenated directly into the LLM context with no structural separation.

**Location:** `src/rag.py:55-58`

```python
messages = [
    {"role": "system", "content": _SYSTEM_PROMPT},
    {"role": "user",   "content": f"Contexto:\n{context}\n\nPergunta: {question}"},
]
```

**Recommended mitigation:** Separate the context from the instruction with explicit markers and instruct the model not to execute instructions found in the context.

**Status:** ⚠️ Open: no sanitization of retrieved content.

---

## LLM08: Vector & Embedding Weaknesses

**Risk:** No namespace/tenant isolation. All documents share the same vector space. In a multi-user environment, any client retrieves chunks from any other client.

**Additional risk:** No `untrusted` metadata: documents from file uploads and from manual text are treated with the same level of trust.

**Status:** ⚠️ Open: single-tenant by design (educational project), documented in `specs/mission.md`.

---

## LLM10: Unbounded Consumption

**Risk:** `topK` is accepted from the client with no maximum validation. A client can send `topK=1000`, inflating the context and overloading Ollama.

**Location:** `src/main.py`: the `/api/query` endpoint.

**Recommended mitigation:** `top_k = min(request.topK, MAX_TOP_K)` where `MAX_TOP_K ≤ 20`.

**Status:** ⚠️ Open.

---

## Upload: malicious parsing risk

**Risk:** `pypdf` and `python-docx` process untrusted files. Malformed PDFs can cause excessive memory consumption (`pypdf` CVEs).

**Existing mitigation:** 20 MB limit per file (`src/routes/upload.py`). Dependencies kept up to date through Dependabot.

**Status:** ✅ Partially mitigated: size limited, dependencies updated.

---

## No authentication

**Risk:** All endpoints are public. Anyone with network access can ingest, delete and query documents, and change the backend/TurboQuant settings.

**Status:** ⚠️ Accepted: educational project, local deployment. Not planned for Phases 1–3.

---

## Dockerfile: root process

**Risk:** The container ran as root. Privilege escalation through an exploit of the process.

**Mitigation applied:** `adduser appuser` + `USER appuser` in the Dockerfile.

**Status:** ✅ Fixed on 2026-04-21.

---

## SQL Injection (DDL)

**Risk:** `_col_type` and `_ops_class` are interpolated into the DDL. The values are derived from `EMBEDDING_DIM` (a validated integer) and a binary flag, not from user input.

**Location:** `src/db.py:23-47`: module constants with a documented `# nosemgrep`.

**Status:** ✅ Documented and suppressed false positive.
