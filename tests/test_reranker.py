import sys
import threading
import time
import types

import pytest

from src import reranker

DOCS = [
    {"id": 1, "content": "cats like fish"},
    {"id": 2, "content": "pgvector stores vectors in postgres"},
    {"id": 3, "content": "hnsw is a graph index for vector search"},
]
QUERY = "hnsw graph index vector search"


class FakeCrossEncoder:
    """Scores a pair by how many words the query and the chunk share."""

    def predict(self, pairs):
        return [len(set(q.split()) & set(d.split())) for q, d in pairs]


@pytest.fixture
def model(monkeypatch):
    """A loaded fake model.  Also pretends the `rerank` extra is installed, so the suite
    passes with or without sentence-transformers/PyTorch (CI runs without them)."""
    monkeypatch.setattr(reranker, "_model", FakeCrossEncoder())
    monkeypatch.setattr(reranker, "is_available", lambda: True)


def enable(top_n=3, top_k=2):
    reranker.set_config(True, top_n, top_k)


class TestRerank:
    def test_disabled_returns_the_documents_untouched(self, monkeypatch):
        monkeypatch.setattr(reranker, "_load_model", lambda: pytest.fail("model must not load"))
        docs, record = reranker.rerank_with_record(QUERY, DOCS)
        assert docs is DOCS
        assert record is None

    def test_reorders_by_cross_encoder_score_and_keeps_top_k(self, model):
        enable(top_n=3, top_k=2)
        docs, _ = reranker.rerank_with_record(QUERY, DOCS)
        assert [d["id"] for d in docs] == [3, 1]  # ties keep their vector-search order

    def test_rerank_is_a_thin_wrapper(self, model):
        enable()
        assert [d["id"] for d in reranker.rerank(QUERY, DOCS)] == [3, 1]

    def test_empty_candidates(self, model):
        enable()
        assert reranker.rerank_with_record(QUERY, []) == ([], None)

    def test_record_describes_the_call(self, model):
        enable(top_n=3, top_k=2)
        _, record = reranker.rerank_with_record(QUERY, DOCS)
        assert record["n_candidates"] == 3
        assert record["n_selected"] == 2
        assert record["rank_changes"] == [
            {"id": 3, "from": 2, "to": 0},
            {"id": 1, "from": 0, "to": 1},
        ]
        assert record["scores"] == [0.0, 0.0, 5.0]
        assert isinstance(record["latency_ms"], float)

    def test_the_users_question_is_never_stored(self, model):
        """GET /api/reranker/metrics is unauthenticated; it must not leak questions."""
        enable()
        reranker.rerank(QUERY, DOCS)
        assert all("query" not in r for r in reranker.get_metrics())
        assert QUERY not in repr(reranker.get_metrics())

    def test_summary(self, model):
        enable()
        reranker.rerank(QUERY, DOCS)
        summary = reranker.get_summary()
        assert summary["count"] == 1
        assert summary["avg_rank_improvement"] == 0.5  # (+2 and -1) / 2

    def test_summary_is_empty_without_data(self):
        assert reranker.get_summary() == {}

    def test_metrics_are_bounded(self, model):
        enable()
        for _ in range(60):
            reranker.rerank(QUERY, DOCS)
        assert len(reranker.get_metrics()) == 50


class TestConfig:
    def test_candidate_pool_size_depends_on_enabled(self):
        assert reranker.get_top_n(fallback=3) == 3
        reranker.set_config(True, 12, 4)
        assert reranker.get_top_n(fallback=3) == 12

    def test_config_reports_model_status(self, model):
        cfg = reranker.set_config(True, 10, 3)
        assert cfg["enabled"] is True
        assert cfg["loaded"] is True
        assert cfg["loading"] is False
        assert cfg["model"] == "cross-encoder/ms-marco-MiniLM-L-6-v2"


class TestOptionalDependency:
    def test_missing_extra_gives_an_actionable_error(self, monkeypatch):
        monkeypatch.setattr(reranker, "_model", None)
        monkeypatch.setattr(reranker, "is_available", lambda: False)
        enable()
        with pytest.raises(reranker.RerankerUnavailable, match="--extra rerank"):
            reranker.rerank(QUERY, DOCS)


class TestLoading:
    @pytest.fixture
    def fake_library(self, monkeypatch):
        """A stand-in ``sentence_transformers`` whose model takes a moment to load."""
        loads = []

        class SlowCrossEncoder(FakeCrossEncoder):
            def __init__(self, name):
                time.sleep(0.2)
                loads.append(name)

        module = types.ModuleType("sentence_transformers")
        module.CrossEncoder = SlowCrossEncoder
        monkeypatch.setitem(sys.modules, "sentence_transformers", module)
        monkeypatch.setattr(reranker, "_model", None)
        monkeypatch.setattr(reranker, "is_available", lambda: True)
        return loads

    def test_concurrent_first_requests_load_the_model_once(self, fake_library):
        threads = [threading.Thread(target=reranker._load_model) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(fake_library) == 1

    def test_warmup_loads_in_the_background(self, fake_library):
        reranker.warmup()
        deadline = time.time() + 3
        while reranker.get_config()["loaded"] is False and time.time() < deadline:
            time.sleep(0.02)
        assert reranker.get_config()["loaded"] is True
        assert len(fake_library) == 1

    def test_warmup_is_a_noop_once_loaded(self, model, monkeypatch):
        monkeypatch.setattr(reranker, "_load_model", lambda: pytest.fail("already loaded"))
        reranker.warmup()
