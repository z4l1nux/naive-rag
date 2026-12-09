"""
HTTP contract tests that never reach the database: every rejection happens first.

They also pin down the error *shape*: every error is ``{"detail": ...}``.  The web UI used
to read ``data.error`` instead, so no server message ever reached the user.
"""

import pytest
from ollama import AsyncClient

from src import __version__, config, embeddings, reranker
from tests.helpers import make_docx, make_encrypted_pdf


def upload(client, name="a.txt", content=b"hello world, this is some text", **form):
    return client.post("/api/upload", files={"file": (name, content)}, data=form)


def detail(response) -> str:
    body = response.json()
    assert list(body) == ["detail"], f"unexpected error shape: {body}"
    return body["detail"] if isinstance(body["detail"], str) else str(body["detail"])


class TestUploadRejections:
    async def test_unsupported_type(self, client):
        response = await upload(client, "virus.exe")
        assert response.status_code == 415
        assert "Unsupported file type" in detail(response)

    async def test_no_file(self, client):
        assert (await client.post("/api/upload")).status_code == 422

    @pytest.mark.parametrize("size", [0, 99, 8001, -5])
    async def test_chunk_size_out_of_range(self, client, size):
        assert (await upload(client, chunkSize=str(size), overlap="0")).status_code == 422

    async def test_negative_overlap(self, client):
        assert (await upload(client, chunkSize="500", overlap="-1")).status_code == 422

    async def test_overlap_larger_than_half_the_chunk(self, client):
        response = await upload(client, chunkSize="200", overlap="150")
        assert response.status_code == 422
        assert "half of chunkSize" in detail(response)

    async def test_too_large(self, client, monkeypatch):
        monkeypatch.setattr(config, "MAX_FILE_SIZE", 100)
        response = await upload(client, content=b"x" * 101)
        assert response.status_code == 413
        assert "limit" in detail(response)

    async def test_non_utf8_text_is_a_client_error_not_a_crash(self, client):
        response = await upload(client, content="ação".encode("latin-1") * 5)
        assert response.status_code == 422
        assert "UTF-8" in detail(response)

    async def test_corrupt_pdf(self, client):
        response = await upload(client, "a.pdf", b"%PDF-1.4 not a pdf")
        assert response.status_code == 422
        assert "Could not read the PDF" in detail(response)

    async def test_password_protected_pdf(self, client):
        response = await upload(client, "a.pdf", make_encrypted_pdf())
        assert response.status_code == 422
        assert "password" in detail(response)

    async def test_corrupt_docx(self, client):
        response = await upload(client, "a.docx", b"not a zip")
        assert response.status_code == 422

    async def test_empty_file(self, client):
        response = await upload(client, content=b"")
        assert response.status_code == 422
        assert "No text found" in detail(response)

    async def test_too_many_chunks(self, client, monkeypatch):
        monkeypatch.setattr(config, "MAX_CHUNKS_PER_FILE", 3)
        response = await upload(client, content=b"word " * 2000, chunkSize="100", overlap="0")
        assert response.status_code == 413
        assert "chunks" in detail(response)

    async def test_internal_errors_are_not_echoed(self, client):
        response = await upload(client, "a.pdf", b"%PDF-1.4 not a pdf")
        assert "Traceback" not in response.text
        assert "pypdf" not in response.text

    async def test_parse_errors_use_the_detail_key(self, client):
        # a valid docx but with no text
        response = await upload(client, "empty.docx", make_docx([]))
        assert response.status_code == 422
        detail(response)


class TestDocumentRejections:
    @pytest.mark.parametrize("content", ["", "   \n\t  "])
    async def test_blank_content(self, client, content):
        assert (await client.post("/api/documents", json={"content": content})).status_code == 422

    async def test_missing_content(self, client):
        assert (await client.post("/api/documents", json={})).status_code == 422

    async def test_too_long_for_a_single_embedding(self, client):
        too_long = "x" * (config.MAX_DOCUMENT_CHARS + 1)
        assert (await client.post("/api/documents", json={"content": too_long})).status_code == 422


class TestQueryRejections:
    @pytest.mark.parametrize("question", ["", "   "])
    async def test_blank_question(self, client, question):
        assert (await client.post("/api/query", json={"question": question})).status_code == 422

    @pytest.mark.parametrize("top_k", [0, -1, config.MAX_TOP_K + 1, 100000])
    async def test_top_k_is_bounded(self, client, top_k):
        response = await client.post("/api/query", json={"question": "hi", "topK": top_k})
        assert response.status_code == 422

    async def test_question_length_is_bounded(self, client):
        long = "x" * (config.MAX_QUESTION_CHARS + 1)
        assert (await client.post("/api/query", json={"question": long})).status_code == 422


class TestSettings:
    async def test_defaults(self, client):
        assert (await client.get("/api/turboquant/config")).json() == {
            "enabled": False,
            "mode": "off",
        }
        backend = (await client.get("/api/backend/config")).json()
        assert backend["backend"] == "ollama"
        assert backend["llamacpp_host"] == config.LLAMACPP_HOST
        assert (await client.get("/api/reranker/config")).json()["enabled"] is False

    async def test_turboquant_round_trip(self, client):
        response = await client.post(
            "/api/turboquant/config", json={"enabled": True, "mode": "standard"}
        )
        assert response.json() == {"enabled": True, "mode": "standard"}
        assert (await client.get("/api/turboquant/config")).json()["mode"] == "standard"

    async def test_an_invalid_profile_is_rejected_instead_of_silently_becoming_off(self, client):
        response = await client.post(
            "/api/turboquant/config", json={"enabled": True, "mode": "bogus"}
        )
        assert response.status_code == 422

    async def test_an_invalid_backend_is_rejected_instead_of_silently_becoming_ollama(self, client):
        assert (
            await client.post("/api/backend/config", json={"backend": "nonsense"})
        ).status_code == 422

    async def test_backend_switch(self, client):
        response = await client.post("/api/backend/config", json={"backend": "llamacpp"})
        assert response.json()["backend"] == "llamacpp"

    @pytest.mark.parametrize(
        ("top_n", "top_k"),
        [
            (3, 3),
            (3, 5),
            (1, 1),
            (10, 0),
            (config.MAX_RERANK_TOP_N + 1, 3),
            (10_000_000, 3),
            (10, 21),
        ],
    )
    async def test_reranker_limits(self, client, top_n, top_k):
        response = await client.post(
            "/api/reranker/config", json={"enabled": False, "top_n": top_n, "top_k": top_k}
        )
        assert response.status_code == 422

    async def test_top_n_must_exceed_top_k_says_so(self, client):
        response = await client.post(
            "/api/reranker/config", json={"enabled": False, "top_n": 3, "top_k": 3}
        )
        assert "top_n must be greater than top_k" in str(response.json())

    async def test_enabling_without_the_optional_extra_explains_how_to_install_it(
        self, client, monkeypatch
    ):
        monkeypatch.setattr(reranker, "is_available", lambda: False)
        response = await client.post("/api/reranker/config", json={"enabled": True})
        assert response.status_code == 422
        assert "uv sync --extra rerank" in detail(response)

    async def test_disabling_never_needs_the_extra(self, client, monkeypatch):
        monkeypatch.setattr(reranker, "is_available", lambda: False)
        response = await client.post("/api/reranker/config", json={"enabled": False})
        assert response.status_code == 200

    async def test_enabling_starts_loading_the_model_in_the_background(self, client, monkeypatch):
        calls = []
        monkeypatch.setattr(reranker, "is_available", lambda: True)
        monkeypatch.setattr(reranker, "warmup", lambda: calls.append("warmup"))
        response = await client.post(
            "/api/reranker/config", json={"enabled": True, "top_n": 8, "top_k": 2}
        )
        assert response.status_code == 200
        body = response.json()
        assert (body["enabled"], body["top_n"], body["top_k"]) == (True, 8, 2)
        assert calls == ["warmup"]

    async def test_metrics_endpoints_start_empty(self, client):
        assert (await client.get("/api/turboquant/metrics")).json()["records"] == []
        assert (await client.get("/api/reranker/metrics")).json() == {"records": [], "summary": {}}


class TestBackendErrors:
    async def test_ollama_down_is_a_503_with_instructions(self, client, monkeypatch):
        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        response = await client.post("/api/documents", json={"content": "hello"})
        assert response.status_code == 503
        assert "ollama serve" in detail(response)

    async def test_missing_embedding_model_is_a_502_that_says_how_to_pull_it(
        self, client, monkeypatch
    ):
        monkeypatch.setattr(config, "EMBED_MODEL", "not-pulled:1b")

        async def embed(model="", input=""):
            raise embeddings.ResponseError(
                '{"error": "model not found, try pulling it first"}', 404
            )

        monkeypatch.setattr(embeddings.client, "embed", embed)
        response = await client.post("/api/documents", json={"content": "hello"})
        assert response.status_code == 502
        assert "ollama pull not-pulled:1b" in detail(response)

    async def test_wrong_embedding_size_is_diagnosed(self, client, monkeypatch):
        monkeypatch.setattr(config, "EMBEDDING_DIM", 1024)
        response = await client.post("/api/documents", json={"content": "hello"})
        assert response.status_code == 502
        assert "768-dimensional" in detail(response) and "EMBEDDING_DIM=1024" in detail(response)


class TestHealthWithoutDatabase:
    async def test_database_down_is_a_503(self, client):
        from src import db

        await db.close_db()
        response = await client.get("/api/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "degraded"
        assert body["database"] == {"ok": False}
        assert body["version"] == __version__

    async def test_missing_models_are_listed_with_the_command_to_fix_them(
        self, client, monkeypatch
    ):
        monkeypatch.setattr(config, "EMBED_MODEL", "nope:1b")
        ollama = (await client.get("/api/health")).json()["ollama"]
        assert ollama["ok"] is False
        assert ollama["missing_models"] == ["nope:1b"]
        assert "ollama pull nope:1b" in ollama["message"]

    async def test_a_model_name_without_a_tag_means_latest(self, client, monkeypatch):
        monkeypatch.setattr(config, "EMBED_MODEL", "embeddinggemma")
        monkeypatch.setattr(config, "TEXT_MODEL", "gemma4")
        assert (await client.get("/api/health")).json()["ollama"]["ok"] is True

    async def test_text_model_is_not_required_when_llamacpp_generates(self, client, monkeypatch):
        monkeypatch.setattr(config, "TEXT_MODEL", "not-in-ollama:1b")
        await client.post("/api/backend/config", json={"backend": "llamacpp"})
        assert (await client.get("/api/health")).json()["ollama"]["ok"] is True

    async def test_ollama_unreachable(self, client, monkeypatch):
        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        ollama = (await client.get("/api/health")).json()["ollama"]
        assert ollama["ok"] is False
        assert "ollama serve" in ollama["message"]


async def test_static_ui_is_served(client):
    response = await client.get("/")
    assert response.status_code == 200
    assert "<html" in response.text


async def test_openapi_version_tracks_the_package_version(client):
    assert (await client.get("/openapi.json")).json()["info"]["version"] == __version__
