"""
HTTP contract tests that never reach the database: every rejection happens first.

They also pin down the error *shape*: every error is ``{"detail": ...}``.  The web UI used
to read ``data.error`` instead, so no server message ever reached the user.
"""

import threading

import pytest
from ollama import AsyncClient

from src import __version__, config, embeddings, middleware, reranker
from src.routes import upload as upload_route
from tests.helpers import make_docx, make_encrypted_pdf, url_with_credentials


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

    async def test_text_that_cannot_fit_is_refused_before_it_is_split(self, client, monkeypatch):
        """N chunks of `size` characters hold at most N * size: no need to chunk to know."""
        monkeypatch.setattr(config, "MAX_CHUNKS_PER_FILE", 2)

        def must_not_run(*args, **kwargs):
            pytest.fail("the text was split even though it can never fit")

        monkeypatch.setattr(upload_route, "chunk_text", must_not_run)

        response = await upload(client, content=b"word " * 400, chunkSize="100", overlap="0")

        assert response.status_code == 413
        assert "2 chunks of 100 characters" in detail(response)

    async def test_parsing_does_not_run_on_the_event_loop_or_the_default_pool(
        self, client, monkeypatch
    ):
        seen = []

        def spy(data, filename):
            seen.append(threading.current_thread().name)
            raise upload_route.ParseError("stop here")

        monkeypatch.setattr(upload_route, "extract_text", spy)

        assert (await upload(client)).status_code == 422
        assert seen and seen[0].startswith("parse")

    async def test_internal_errors_are_not_echoed(self, client):
        response = await upload(client, "a.pdf", b"%PDF-1.4 not a pdf")
        assert "Traceback" not in response.text
        assert "pypdf" not in response.text

    async def test_parse_errors_use_the_detail_key(self, client):
        # a valid docx but with no text
        response = await upload(client, "empty.docx", make_docx([]))
        assert response.status_code == 422
        detail(response)


class TestSafeFilename:
    def test_only_the_last_path_component_survives(self):
        assert upload_route.safe_filename("../../etc/passwd.txt") == "passwd.txt"
        assert upload_route.safe_filename("C:\\Users\\me\\notes.md") == "notes.md"

    def test_control_characters_and_lone_surrogates_are_removed(self):
        assert upload_route.safe_filename("no\x00te\n\ts\ud800.txt") == "notes.txt"

    def test_a_long_name_loses_its_stem_never_its_extension(self):
        name = upload_route.safe_filename("a" * 400 + ".pdf")
        assert len(name) == 255 and name.endswith(".pdf")

    def test_a_long_name_without_an_extension_is_simply_cut(self):
        assert len(upload_route.safe_filename("b" * 400)) == 255

    def test_a_long_bogus_extension_does_not_eat_the_name(self):
        name = upload_route.safe_filename("c" * 50 + "." + "x" * 300)
        assert len(name) == 255 and name.startswith("c" * 50)

    def test_nothing_left_means_no_file(self):
        assert upload_route.safe_filename("\x00\x01") == ""


class TestRequestBodyLimits:
    """The size is checked while the body arrives, not after the framework has read it all."""

    async def test_a_json_body_over_the_limit_is_refused(self, client):
        big = '{"content": "' + "x" * (middleware.MAX_JSON_BODY + 1) + '"}'
        response = await client.post(
            "/api/documents", content=big, headers={"content-type": "application/json"}
        )
        assert response.status_code == 413
        assert "KB limit" in detail(response)

    async def test_a_body_without_content_length_is_cut_off_too(self, client):
        async def chunks():
            for _ in range(5):
                yield b"x" * (middleware.MAX_JSON_BODY // 4)

        request = client.build_request(
            "POST", "/api/query", content=chunks(), headers={"content-type": "application/json"}
        )
        assert "content-length" not in request.headers
        response = await client.send(request)

        assert response.status_code == 413
        assert "KB limit" in detail(response)

    async def test_uploads_get_the_file_limit_plus_room_for_the_form(self, client, monkeypatch):
        monkeypatch.setattr(config, "MAX_FILE_SIZE", 1024 * 1024)
        # Over MAX_FILE_SIZE but within the multipart allowance: the route's own, clearer message.
        slightly_over = await upload(client, content=b"x" * (1024 * 1024 + 10))
        assert slightly_over.status_code == 413
        assert "exceeds the 1 MB limit" in detail(slightly_over)

        # Far beyond it: refused before the form is parsed at all.
        way_over = await upload(client, content=b"x" * (3 * 1024 * 1024))
        assert way_over.status_code == 413
        assert "KB limit" in detail(way_over)

    def test_limits_per_path(self, monkeypatch):
        monkeypatch.setattr(config, "MAX_FILE_SIZE", 5 * 1024 * 1024)
        assert (
            middleware.limit_for("/api/upload") == 5 * 1024 * 1024 + middleware.MULTIPART_OVERHEAD
        )
        assert middleware.limit_for("/api/upload/") == middleware.limit_for("/api/upload")
        assert middleware.limit_for("/api/documents") == middleware.MAX_JSON_BODY
        assert middleware.limit_for("/api/query") == middleware.MAX_JSON_BODY

    @staticmethod
    async def call(headers, incoming, path="/api/documents"):
        """Run one request through the middleware alone; returns (app_ran, sent, reads)."""
        ran, sent, reads = [], [], []

        async def app(scope, receive, send):
            ran.append(True)

        async def receive():
            reads.append(True)
            return incoming.pop(0) if incoming else {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "path": path, "headers": headers}
        await middleware.BodyLimitMiddleware(app)(scope, receive, send)
        return ran, sent, reads

    async def test_an_announced_size_over_the_limit_never_reaches_the_application(self):
        too_big = str(middleware.MAX_JSON_BODY + 1).encode()
        incoming = [{"type": "http.request", "body": b"x" * 100, "more_body": False}]

        ran, sent, _ = await self.call([(b"content-length", too_big)], incoming)

        assert not ran
        assert sent[0]["status"] == 413 and b"KB limit" in sent[1]["body"]
        assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}

    async def test_the_rest_of_a_rejected_body_is_read_and_thrown_away(self):
        """Closing on unread data makes the OS reset the connection: the client would see a
        network error instead of the 413.  (A live-server check showed exactly that.)"""
        too_big = str(middleware.MAX_JSON_BODY + 1).encode()
        incoming = [{"type": "http.request", "body": b"x" * 10, "more_body": True}] * 5
        incoming.append({"type": "http.request", "body": b"", "more_body": False})

        _, sent, reads = await self.call([(b"content-length", too_big)], incoming)

        assert len(reads) == 6 and sent[0]["status"] == 413

    async def test_draining_stops_at_a_size_limit(self, monkeypatch):
        monkeypatch.setattr(middleware, "DRAIN_MAX_BYTES", 100)
        too_big = str(middleware.MAX_JSON_BODY + 1).encode()
        incoming = [{"type": "http.request", "body": b"x" * 40, "more_body": True}] * 50

        _, _, reads = await self.call([(b"content-length", too_big)], incoming)

        assert len(reads) == 3  # 40 + 40 + 40 >= 100

    async def test_a_client_that_asked_to_continue_is_not_invited_to_send(self):
        too_big = str(middleware.MAX_JSON_BODY + 1).encode()
        headers = [(b"content-length", too_big), (b"expect", b"100-continue")]

        _, sent, reads = await self.call(headers, [])

        assert sent[0]["status"] == 413 and reads == []

    async def test_other_protocols_pass_straight_through(self):
        reached = []

        async def app(scope, receive, send):
            reached.append(scope["type"])

        await middleware.BodyLimitMiddleware(app)({"type": "lifespan"}, None, None)
        assert reached == ["lifespan"]

    async def test_ordinary_requests_are_unaffected(self, client):
        assert (await client.get("/api/turboquant/config")).status_code == 200
        response = await client.post("/api/query", json={"question": "  "})
        assert response.status_code == 422


class TestDocumentRejections:
    @pytest.mark.parametrize("content", ["", "   \n\t  "])
    async def test_blank_content(self, client, content):
        assert (await client.post("/api/documents", json={"content": content})).status_code == 422

    async def test_missing_content(self, client):
        assert (await client.post("/api/documents", json={})).status_code == 422

    async def test_too_long_for_a_single_embedding(self, client):
        too_long = "x" * (config.MAX_DOCUMENT_CHARS + 1)
        assert (await client.post("/api/documents", json={"content": too_long})).status_code == 422


class TestValidationErrors:
    """The 422 explains the problem without repeating the input or choking on it."""

    @pytest.mark.parametrize(
        ("url", "raw"),
        [
            ("/api/query", '{"question": "hi\\ud800"}'),
            ("/api/documents", '{"content": "hi\\ud800"}'),
            ("/api/turboquant/config", '{"enabled": true, "mode": "\\ud800"}'),
            ("/api/backend/config", '{"backend": "\\udfff"}'),
        ],
    )
    async def test_a_lone_surrogate_is_a_422_not_a_500(self, client, url, raw):
        response = await client.post(url, content=raw, headers={"content-type": "application/json"})

        assert response.status_code == 422
        body = response.json()  # parsing it proves the body was valid UTF-8
        assert isinstance(body["detail"], list) and body["detail"][0]["msg"]

    async def test_the_rejected_input_is_not_echoed(self, client):
        response = await client.post("/api/query", json={"question": "x", "topK": 999})

        assert response.status_code == 422
        entry = response.json()["detail"][0]
        assert set(entry) == {"loc", "msg", "type"}
        assert entry["loc"] == ["body", "topK"]
        assert "999" not in response.text

    async def test_a_long_rejected_input_is_not_repeated_back(self, client):
        too_long = "x" * (config.MAX_QUESTION_CHARS + 50)
        response = await client.post("/api/query", json={"question": too_long})

        assert response.status_code == 422
        assert len(response.text) < 500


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

    async def test_credentials_in_the_ollama_url_never_reach_the_client(self, client, monkeypatch):
        monkeypatch.setattr(config, "OLLAMA_HOST", url_with_credentials("ollama.internal:11434"))
        body = (await client.get("/api/health")).json()["ollama"]
        assert body["host"] == "http://ollama.internal:11434"

        monkeypatch.setattr(embeddings, "client", AsyncClient(host="http://127.0.0.1:9"))
        down = (await client.get("/api/health")).json()["ollama"]
        assert "hunter2" not in str(down) and "admin" not in str(down)

    async def test_credentials_in_the_llamacpp_url_never_reach_the_client(
        self, client, monkeypatch
    ):
        monkeypatch.setattr(
            config, "LLAMACPP_HOST", url_with_credentials("llama.internal:8080", "user", "s3cret")
        )
        for response in (
            await client.get("/api/backend/config"),
            await client.post("/api/backend/config", json={"backend": "llamacpp"}),
        ):
            assert response.json()["llamacpp_host"] == "http://llama.internal:8080"
            assert "s3cret" not in response.text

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
