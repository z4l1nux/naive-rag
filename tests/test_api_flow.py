"""End-to-end through the real app: HTTP -> chunk -> embed -> pgvector -> retrieve -> stream."""

import asyncio
import math

import pytest
from ollama import AsyncClient

from src import config, embeddings, reranker
from tests import fake_ollama
from tests.helpers import make_docx, make_pdf, parse_sse
from tests.test_reranker import FakeCrossEncoder

pytestmark = pytest.mark.integration

PROSE = (
    "HNSW is a graph based index for approximate nearest neighbour search. "
    "Cats are small carnivorous mammals that like fish and warm milk. "
    "PostgreSQL stores relational data in tables made of rows and columns. "
) * 12


def upload(client, name="notes.txt", content=None, **form):
    content = PROSE.encode() if content is None else content
    form = {"chunkSize": "300", "overlap": "40", **form}
    return client.post("/api/upload", files={"file": (name, content)}, data=form)


def embed_calls():
    return [c for c in fake_ollama.calls if c["path"] == "/api/embed"]


async def ask(client, question, **extra):
    response = await client.post("/api/query", json={"question": question, **extra})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


class TestUpload:
    async def test_import_and_list(self, client, db_ready):
        response = await upload(client)
        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "notes.txt" and body["chunks"] > 3

        files = (await client.get("/api/documents/files")).json()
        assert [(f["source_file"], f["chunk_count"]) for f in files] == [
            ("notes.txt", body["chunks"])
        ]

    async def test_reimporting_the_same_file_does_not_duplicate_its_chunks(self, client, db_ready):
        first = (await upload(client)).json()["chunks"]
        second = (await upload(client)).json()["chunks"]
        assert first == second

        files = (await client.get("/api/documents/files")).json()
        assert [(f["source_file"], f["chunk_count"]) for f in files] == [("notes.txt", first)]

    async def test_a_changed_file_replaces_the_old_content(self, client, db_ready):
        await upload(client, content=b"The old version talks about gardening and tomatoes today.")
        await upload(client, content=b"The new version talks about databases and indexes today.")
        events = await ask(client, "gardening tomatoes", topK=5)
        sources = next(e for e in events if e["type"] == "sources")["sources"]
        assert all("gardening" not in s["content"] for s in sources)

    async def test_chunks_are_embedded_in_batches_through_the_modern_endpoint(
        self, client, db_ready
    ):
        chunks = (await upload(client)).json()["chunks"]

        calls = embed_calls()
        assert len(calls) == math.ceil(chunks / config.EMBED_BATCH_SIZE)
        assert sum(len(c["body"]["input"]) for c in calls) == chunks
        assert not any(c["path"] == "/api/embeddings" for c in fake_ollama.calls), "legacy endpoint"

    async def test_model_prefixes_are_applied_to_documents_and_queries(
        self, client, db_ready, monkeypatch
    ):
        monkeypatch.setattr(config, "EMBED_DOCUMENT_PREFIX", "title: none | text: ")
        monkeypatch.setattr(config, "EMBED_QUERY_PREFIX", "task: search result | query: ")
        await upload(client, content=b"Some sentence that is long enough to be stored as a chunk.")
        await ask(client, "what is stored?")

        doc_call, query_call = embed_calls()[0], embed_calls()[-1]
        assert doc_call["body"]["input"][0].startswith("title: none | text: Some sentence")
        assert query_call["body"]["input"] == ["task: search result | query: what is stored?"]

    @pytest.mark.parametrize("name", ["../../evil.txt", "C:\\Users\\x\\evil.txt", "a/b/evil.txt"])
    async def test_path_components_are_stripped_from_file_names(self, client, db_ready, name):
        assert (await upload(client, name=name)).json()["source"] == "evil.txt"

    async def test_nul_characters_do_not_break_the_import(self, client, db_ready):
        """PostgreSQL refuses NUL in text; PDF extractors emit it.  It used to be a 500."""
        content = b"Vector\x00 search with pgvector is fast.\x00 " * 20
        response = await upload(client, content=content)

        assert response.status_code == 200
        stored = db_ready.execute("SELECT content FROM documents").fetchall()
        assert stored and all("\x00" not in row["content"] for row in stored)

    async def test_a_long_file_name_keeps_its_extension_and_can_be_listed_and_deleted(
        self, client, db_ready
    ):
        name = "x" * 400 + ".txt"
        source = (await upload(client, name=name)).json()["source"]

        assert len(source) == 255 and source.endswith(".txt")
        assert [f["source_file"] for f in (await client.get("/api/documents/files")).json()] == [
            source
        ]
        assert (await client.delete(f"/api/documents/files/{source}")).status_code == 200

    async def test_the_same_file_uploaded_twice_at_once_is_stored_once(self, client, db_ready):
        first, second = await asyncio.gather(upload(client), upload(client))
        assert first.status_code == second.status_code == 200
        files = (await client.get("/api/documents/files")).json()
        assert [(f["source_file"], f["chunk_count"]) for f in files] == [
            ("notes.txt", first.json()["chunks"])
        ]

    async def test_pdf_and_docx(self, client, db_ready):
        pdf = await upload(client, "paper.pdf", make_pdf("Vector search with pgvector is fast"))
        docx = await upload(
            client, "memo.docx", make_docx(["A memo about HNSW indexes."], [["k", "v"]])
        )
        assert pdf.status_code == 200 and docx.status_code == 200

    async def test_ollama_down_changes_nothing(self, client, db_ready, monkeypatch):
        before = (await upload(client)).json()["chunks"]

        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        response = await upload(client, content=b"Replacement content that will never be indexed.")

        assert response.status_code == 503
        assert "ollama serve" in response.json()["detail"]
        files = (await client.get("/api/documents/files")).json()
        assert [(f["source_file"], f["chunk_count"]) for f in files] == [("notes.txt", before)]


class TestDocuments:
    async def test_add_list_delete(self, client, db_ready):
        created = await client.post("/api/documents", json={"content": "  A standalone note.  "})
        assert created.status_code == 201
        doc = created.json()
        assert doc["content"] == "A standalone note."  # stripped
        assert doc["source_file"] is None

        assert [d["id"] for d in (await client.get("/api/documents")).json()] == [doc["id"]]
        assert (await client.delete(f"/api/documents/{doc['id']}")).status_code == 204
        assert (await client.get("/api/documents")).json() == []

    async def test_nul_characters_are_stripped(self, client, db_ready):
        raw = '{"content": "before\\u0000 middle after"}'  # a JSON escape, as a client sends it
        created = await client.post(
            "/api/documents", content=raw, headers={"content-type": "application/json"}
        )
        assert created.status_code == 201
        assert created.json()["content"] == "before middle after"

    async def test_deleting_a_missing_document(self, client, db_ready):
        response = await client.delete("/api/documents/9999")
        assert response.status_code == 404
        assert response.json() == {"detail": "Document not found."}

    async def test_a_chunk_of_an_imported_file_is_not_a_document(self, client, db_ready):
        """GET /api/documents lists free text only, so DELETE must not reach file chunks either:
        a file is removed as a whole, through its own route."""
        chunks = (await upload(client)).json()["chunks"]
        chunk_id = db_ready.execute("SELECT id FROM documents LIMIT 1").fetchone()["id"]

        response = await client.delete(f"/api/documents/{chunk_id}")

        assert response.status_code == 404
        files = (await client.get("/api/documents/files")).json()
        assert [f["chunk_count"] for f in files] == [chunks]

    async def test_delete_a_file_and_all_its_chunks(self, client, db_ready):
        chunks = (await upload(client)).json()["chunks"]
        response = await client.delete("/api/documents/files/notes.txt")
        assert response.json() == {"deleted": chunks}
        assert (await client.delete("/api/documents/files/notes.txt")).status_code == 404

    async def test_free_text_does_not_appear_among_files(self, client, db_ready):
        await client.post("/api/documents", json={"content": "loose note"})
        assert (await client.get("/api/documents/files")).json() == []


class TestQuery:
    async def test_retrieves_the_relevant_chunk_and_streams_an_answer(self, client, db_ready):
        for text in (
            "HNSW is a graph index used for fast vector search.",
            "Cats are small carnivorous mammals that like fish.",
            "PostgreSQL stores relational data in tables.",
        ):
            await client.post("/api/documents", json={"content": text})

        events = await ask(client, "How does HNSW vector search work?", topK=2)

        kinds = [e["type"] for e in events]
        assert kinds[-2:] == ["sources", "metrics"] and set(kinds[:-2]) == {"token"}
        sources = next(e for e in events if e["type"] == "sources")["sources"]
        assert len(sources) == 2
        assert "HNSW" in sources[0]["content"]
        assert sources[0]["similarity"] > sources[1]["similarity"]

    async def test_a_question_with_a_nul_character_is_still_answered(self, client, db_ready):
        await upload(client)
        raw = '{"question": "what is\\u0000 hnsw?"}'
        response = await client.post(
            "/api/query", content=raw, headers={"content-type": "application/json"}
        )
        events = parse_sse(response.text)
        assert response.status_code == 200
        assert all(e["type"] != "error" for e in events)
        assert embed_calls()[-1]["body"]["input"] == ["what is hnsw?"]

    async def test_sources_name_the_file_they_came_from(self, client, db_ready):
        await upload(client)
        sources = next(e for e in await ask(client, "graph index") if e["type"] == "sources")
        assert {s["source_file"] for s in sources["sources"]} == {"notes.txt"}

    async def test_empty_knowledge_base(self, client, db_ready):
        events = await ask(client, "anything?")
        assert [e["type"] for e in events] == ["token", "sources"]
        assert "No documents found" in events[0]["content"]

    async def test_ollama_down_is_reported_inside_the_stream(self, client, db_ready, monkeypatch):
        await client.post("/api/documents", json={"content": "a note about vectors"})
        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        events = await ask(client, "vectors?")
        assert [e["type"] for e in events] == ["error"]
        assert "Cannot reach Ollama" in events[0]["message"]

    async def test_each_answer_feeds_the_metrics_endpoint(self, client, db_ready):
        await client.post("/api/documents", json={"content": "a note about vectors"})
        await ask(client, "vectors?")
        await ask(client, "notes?")
        metrics = (await client.get("/api/turboquant/metrics")).json()
        assert len(metrics["records"]) == 2
        assert metrics["summary"]["off"]["count"] == 2

    async def test_reranking_end_to_end(self, client, db_ready, monkeypatch):
        monkeypatch.setattr(reranker, "_model", FakeCrossEncoder())
        monkeypatch.setattr(reranker, "is_available", lambda: True)  # no PyTorch needed
        for text in ("cats like fish", "hnsw graph index search", "postgres tables rows"):
            await client.post("/api/documents", json={"content": text})
        await client.post("/api/reranker/config", json={"enabled": True, "top_n": 3, "top_k": 2})

        events = await ask(client, "hnsw graph index search")

        kinds = [e["type"] for e in events]
        assert kinds[-3:] == ["sources", "reranker", "metrics"]
        sources = next(e for e in events if e["type"] == "sources")["sources"]
        assert sources[0]["content"] == "hnsw graph index search" and len(sources) == 2

        metrics = (await client.get("/api/reranker/metrics")).json()
        assert metrics["summary"]["count"] == 1
        assert "hnsw graph index search" not in str(metrics), "questions must not leak"


class TestHealth:
    async def test_everything_up(self, client, db_ready):
        response = await client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["database"] == {"ok": True}
        assert body["ollama"]["ok"] is True and body["ollama"]["missing_models"] == []

    async def test_ollama_trouble_degrades_but_does_not_fail_the_healthcheck(
        self, client, db_ready, monkeypatch
    ):
        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        response = await client.get("/api/health")
        assert response.status_code == 200  # the container is fine; Ollama is the user's to start
        assert response.json()["status"] == "degraded"
