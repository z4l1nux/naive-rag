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
    def test_plan_is_one_consistent_reading_of_the_settings(self):
        assert reranker.get_plan() == reranker.Plan(enabled=False, top_n=10, top_k=3)
        reranker.set_config(True, 12, 4)
        assert reranker.get_plan() == reranker.Plan(enabled=True, top_n=12, top_k=4)

    def test_config_reports_model_status(self, model):
        cfg = reranker.set_config(True, 10, 3)
        assert cfg["enabled"] is True
        assert cfg["loaded"] is True
        assert cfg["loading"] is False
        assert cfg["model"] == "cross-encoder/ms-marco-MiniLM-L-6-v2"


class TestPlan:
    """A question keeps the settings it started with, even if the UI changes them half-way."""

    def test_the_plan_given_wins_over_the_live_settings(self, model):
        reranker.set_config(False, 10, 3)  # live settings say: reranking off
        plan = reranker.Plan(enabled=True, top_n=3, top_k=1)

        docs, record = reranker.rerank_with_record(QUERY, DOCS, plan)

        assert [d["id"] for d in docs] == [3]
        assert record is not None

    def test_a_disabled_plan_skips_the_model_even_if_the_settings_were_switched_on(self, model):
        enable()
        plan = reranker.Plan(enabled=False, top_n=3, top_k=2)
        assert reranker.rerank_with_record(QUERY, DOCS, plan) == (DOCS, None)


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

    def test_loading_is_visible_the_instant_warmup_returns(self, fake_library):
        """The UI asks for the status right after switching reranking on; it used to see
        `loading: false` for a moment and so never showed (or polled for) the download."""
        # Hold the loader back: the background thread cannot even begin, so only warmup() itself
        # can be the reason `loading` is already true.
        with reranker._model_lock:
            reranker.warmup()
            assert reranker.get_config()["loading"] is True

        deadline = time.time() + 3
        while (reranker.get_config()["loading"] or not reranker.get_config()["loaded"]) and (
            time.time() < deadline
        ):
            time.sleep(0.02)
        assert reranker.get_config()["loaded"] is True
        assert reranker.get_config()["loading"] is False

    def test_warmup_is_a_noop_once_loaded(self, model, monkeypatch):
        monkeypatch.setattr(reranker, "_load_model", lambda: pytest.fail("already loaded"))
        reranker.warmup()


class TestLoadFailure:
    """The model cannot be downloaded (offline, bad name): say so once, clearly, and stop trying."""

    @pytest.fixture
    def broken_library(self, monkeypatch):
        attempts = []
        state = {"fail": True}

        class Flaky(FakeCrossEncoder):
            def __init__(self, name):
                attempts.append(name)
                if state["fail"]:
                    raise OSError("cannot reach https://hf.example/?token=abc123 from /srv/secret")

        module = types.ModuleType("sentence_transformers")
        module.CrossEncoder = Flaky
        monkeypatch.setitem(sys.modules, "sentence_transformers", module)
        monkeypatch.setattr(reranker, "_model", None)
        monkeypatch.setattr(reranker, "_load_error", None)
        monkeypatch.setattr(reranker, "is_available", lambda: True)
        return attempts, state

    def test_the_failure_is_a_clear_error_without_the_raw_exception_text(self, broken_library):
        with pytest.raises(reranker.RerankerUnavailable) as caught:
            reranker._load_model()

        message = str(caught.value)
        assert "cross-encoder/ms-marco-MiniLM-L-6-v2" in message and "OSError" in message
        assert "abc123" not in message and "/srv/secret" not in message

    def test_the_ui_gets_the_same_sanitised_message(self, broken_library):
        with pytest.raises(reranker.RerankerUnavailable):
            reranker._load_model()
        error = reranker.get_config()["error"]
        assert "OSError" in error and "abc123" not in error

    def test_later_questions_fail_fast_instead_of_downloading_again(self, broken_library):
        attempts, _ = broken_library
        for _ in range(3):
            with pytest.raises(reranker.RerankerUnavailable):
                reranker._load_model()
        assert len(attempts) == 1

    def test_switching_it_on_again_retries(self, broken_library):
        attempts, state = broken_library
        with pytest.raises(reranker.RerankerUnavailable):
            reranker._load_model()

        state["fail"] = False  # the network is back
        reranker.warmup()
        deadline = time.time() + 3
        while reranker.get_config()["loaded"] is False and time.time() < deadline:
            time.sleep(0.02)

        assert reranker.get_config()["loaded"] is True
        assert reranker.get_config()["error"] is None
        assert len(attempts) == 2
