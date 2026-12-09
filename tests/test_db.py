"""The data layer against a real PostgreSQL + pgvector (skipped when none is reachable)."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg.rows import dict_row

from src import db
from src.db import SchemaMismatch, build_statements
from tests.fake_ollama import embed_text

# Pure unit tests (no database) live at the top; the integration ones are marked below.


class TestBuildStatements:
    @pytest.mark.parametrize(("dim", "column"), [(768, "vector(768)"), (2000, "vector(2000)")])
    def test_plain_vector_up_to_the_hnsw_limit(self, dim, column):
        assert build_statements(dim).column_type == column

    @pytest.mark.parametrize(("dim", "column"), [(2001, "halfvec(2001)"), (4000, "halfvec(4000)")])
    def test_half_precision_beyond_it(self, dim, column):
        assert build_statements(dim).column_type == column

    @pytest.mark.parametrize("dim", [0, -1, 4001])
    def test_impossible_sizes(self, dim):
        with pytest.raises(ValueError, match="EMBEDDING_DIM"):
            build_statements(dim)


class TestWithoutInit:
    async def test_using_the_db_before_init_is_a_clear_error(self):
        await db.close_db()
        with pytest.raises(RuntimeError, match="init_db"), db.get_db():
            pass

    async def test_ping_is_false_when_not_initialised(self):
        await db.close_db()
        assert await db.ping() is False

    async def test_missing_database_url_is_explained(self, monkeypatch):
        monkeypatch.setattr(db.config, "DATABASE_URL", None)
        with pytest.raises(RuntimeError, match=r"DATABASE_URL is not set"):
            await db.init_db()


# ── Integration ──────────────────────────────────────────────────────────────


def _explain_nearest(embedding) -> str:
    """The query plan of a nearest-neighbour search, as the app's own connections run it."""
    with db.get_db() as conn:
        rows = conn.execute(
            "EXPLAIN SELECT id FROM documents ORDER BY embedding <=> %s::vector LIMIT 50",
            (db._vec(embedding),),
        ).fetchall()
    return "\n".join(next(iter(r.values())) for r in rows)


@pytest.mark.integration
class TestPing:
    async def test_true_when_the_database_answers(self, db_ready):
        assert await db.ping() is True

    async def test_does_not_wait_for_the_pools_own_timeout(self, db_ready, monkeypatch):
        """
        With no connection to hand out, the pool makes a caller wait 30 s.  That is what happens
        when PostgreSQL disappears while the app runs (the pool empties and cannot refill), and
        the health check has to answer in seconds.  Here every connection is simply in use.
        """
        monkeypatch.setattr(db, "PING_TIMEOUT_SECONDS", 0.3)
        pool = db._pool
        held = [pool.getconn() for _ in range(pool.max_size)]
        try:
            started = time.monotonic()
            assert await db.ping() is False
            assert time.monotonic() - started < 5
        finally:
            for conn in held:
                pool.putconn(conn)


HNSW = "hnsw is a graph index for approximate vector search"
CATS = "cats like fish and warm milk"
PG = "postgres stores relational tables and rows"


@pytest.mark.integration
class TestQueries:
    async def test_nearest_neighbour_ordering(self, db_ready):
        for text in (CATS, HNSW, PG):
            await db.insert_document(text, embed_text(text))

        hits = await db.find_similar(embed_text("how does hnsw vector search work"), 3)

        assert [h["content"] for h in hits][0] == HNSW
        similarities = [h["similarity"] for h in hits]
        assert similarities == sorted(similarities, reverse=True)
        assert 0 < float(similarities[0]) <= 1

    async def test_limit(self, db_ready):
        for text in (CATS, HNSW, PG):
            await db.insert_document(text, embed_text(text))
        assert len(await db.find_similar(embed_text(HNSW), 2)) == 2

    async def test_a_wide_candidate_pool_is_not_cut_short_by_the_hnsw_index(
        self, db_ready, test_dsn
    ):
        """An HNSW scan stops at `hnsw.ef_search` rows (40 by default), whatever the LIMIT, unless
        iterative scans are on.  They are off in pgvector 0.8 and older, so the reranker, which
        asks for up to 50 candidates, used to get 40 without any warning."""
        dbname = db_ready.execute("SELECT current_database() AS n").fetchone()["n"]
        # Force the planner onto the index (a table this small would be scanned sequentially) and
        # behave like pgvector <= 0.8, where iterative scans are off.
        settings = ("enable_seqscan", "hnsw.iterative_scan")
        db_ready.execute(f'ALTER DATABASE "{dbname}" SET enable_seqscan = off')
        db_ready.execute(f'ALTER DATABASE "{dbname}" SET hnsw.iterative_scan = off')
        await db.close_db()
        await db.init_db(test_dsn, 768)  # fresh connections pick the settings up
        try:
            for i in range(120):
                text = f"document {i} about subject {i % 9} and detail {i * 7}"
                await db.insert_document(text, embed_text(text))

            plan = await asyncio.to_thread(_explain_nearest, embed_text("document 5"))
            assert "Index Scan using documents_embedding_hnsw_idx" in plan, plan[:300]

            assert len(await db.find_similar(embed_text("document 5"), 50)) == 50
        finally:
            for name in settings:
                db_ready.execute(f'ALTER DATABASE "{dbname}" RESET {name}')

    async def test_insert_returns_the_stored_row(self, db_ready):
        row = await db.insert_document("a note", embed_text("a note"))
        assert row["id"] == 1
        assert row["content"] == "a note"
        assert row["source_file"] is None
        assert row["created_at"] is not None

    async def test_free_text_and_files_are_listed_separately(self, db_ready):
        await db.insert_document("loose note", embed_text("loose note"))
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW)), (CATS, embed_text(CATS))])

        assert [d["content"] for d in await db.list_documents()] == ["loose note"]
        files = await db.list_files()
        assert [(f["source_file"], f["chunk_count"]) for f in files] == [("a.txt", 2)]

    async def test_delete_document(self, db_ready):
        row = await db.insert_document("x", embed_text("x"))
        assert await db.delete_document(row["id"]) is True
        assert await db.delete_document(row["id"]) is False

    async def test_delete_document_leaves_the_chunks_of_files_alone(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW))])
        chunk_id = db_ready.execute("SELECT id FROM documents").fetchone()["id"]

        assert await db.delete_document(chunk_id) is False
        assert db_ready.execute("SELECT count(*) AS n FROM documents").fetchone()["n"] == 1

    async def test_delete_file_removes_every_chunk(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW)), (CATS, embed_text(CATS))])
        assert await db.delete_file("a.txt") == 2
        assert await db.delete_file("a.txt") == 0


@pytest.mark.integration
class TestReplaceFileChunks:
    async def test_reimporting_replaces_instead_of_duplicating(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW)), (CATS, embed_text(CATS))])
        await db.replace_file_chunks("a.txt", [(PG, embed_text(PG))])

        assert [(f["source_file"], f["chunk_count"]) for f in await db.list_files()] == [
            ("a.txt", 1)
        ]
        assert [h["content"] for h in await db.find_similar(embed_text(PG), 10)] == [PG]

    async def test_the_same_file_uploaded_twice_at_once_is_stored_once(self, db_ready):
        """Each upload deletes the old rows and inserts the new ones.  Without a lock, two of
        them running together both miss the other's inserts and the file ends up duplicated."""
        chunks = [(f"{HNSW} {i}", embed_text(f"{HNSW} {i}")) for i in range(5)]

        await asyncio.gather(*(db.replace_file_chunks("race.txt", chunks) for _ in range(8)))

        rows = db_ready.execute(
            "SELECT chunk_index FROM documents WHERE source_file = 'race.txt' ORDER BY chunk_index"
        ).fetchall()
        assert [r["chunk_index"] for r in rows] == [0, 1, 2, 3, 4]

    async def test_different_files_do_not_wait_for_each_other(self, db_ready):
        await asyncio.gather(
            *(db.replace_file_chunks(f"f{i}.txt", [(HNSW, embed_text(HNSW))]) for i in range(6))
        )
        assert len(await db.list_files()) == 6

    async def test_other_files_are_untouched(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW))])
        await db.replace_file_chunks("b.txt", [(CATS, embed_text(CATS))])
        await db.replace_file_chunks("a.txt", [(PG, embed_text(PG))])
        assert {f["source_file"] for f in await db.list_files()} == {"a.txt", "b.txt"}

    async def test_chunk_indexes_follow_input_order(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW)), (CATS, embed_text(CATS))])
        rows = db_ready.execute("SELECT content, chunk_index FROM documents ORDER BY id").fetchall()
        assert [(r["content"], r["chunk_index"]) for r in rows] == [(HNSW, 0), (CATS, 1)]

    async def test_a_failure_half_way_keeps_the_previous_version(self, db_ready):
        await db.replace_file_chunks("a.txt", [(HNSW, embed_text(HNSW)), (CATS, embed_text(CATS))])

        wrong_size = [0.1, 0.2, 0.3]  # not 768 dimensions: the second insert fails
        with pytest.raises(Exception, match="dimensions"):
            await db.replace_file_chunks("a.txt", [(PG, embed_text(PG)), ("bad", wrong_size)])

        hits = await db.find_similar(embed_text(HNSW), 10)
        assert sorted(h["content"] for h in hits) == sorted([HNSW, CATS])

    async def test_get_db_rolls_back_on_error(self, db_ready):
        def attempt():
            with db.get_db() as conn:
                conn.execute("INSERT INTO documents (content) VALUES ('ghost')")
                raise RuntimeError("abort")

        with pytest.raises(RuntimeError):
            await asyncio.to_thread(attempt)
        assert db_ready.execute("SELECT count(*) AS n FROM documents").fetchone()["n"] == 0


@pytest.mark.integration
class TestSchema:
    async def test_init_is_idempotent(self, db_ready, test_dsn):
        await db.init_db(test_dsn, 768)
        await db.init_db(test_dsn, 768)
        assert await db.ping() is True

    async def test_ping(self, db_ready):
        assert await db.ping() is True

    async def test_workers_starting_together_on_a_fresh_database_do_not_race(self, new_database):
        """
        Regression: two processes initialising an empty database at the same moment used to
        crash one of them (UniqueViolation from CREATE EXTENSION).  Each thread here plays
        the part of one worker's start-up.
        """
        dsn = new_database()
        workers = 8
        barrier = threading.Barrier(workers)
        stmts = build_statements(768)

        def start_up():
            barrier.wait()  # everyone hits the empty database together
            db._ensure_schema(dsn, stmts)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for future in [pool.submit(start_up) for _ in range(workers)]:
                future.result()  # re-raises whatever a worker died of

        with psycopg.connect(dsn) as inspector:
            assert inspector.execute("SELECT to_regclass('documents')").fetchone()[0] == "documents"

    async def test_a_dimension_mismatch_stops_the_app_with_instructions(self, db_ready, test_dsn):
        with pytest.raises(SchemaMismatch) as excinfo:
            await db.init_db(test_dsn, 1024)
        message = str(excinfo.value)
        assert "vector(768)" in message and "vector(1024)" in message
        assert "EMBEDDING_DIM" in message and "docker compose down -v" in message

    async def test_models_beyond_2000_dimensions_use_halfvec(self, new_database):
        dsn = new_database()
        await db.init_db(dsn, 3072)
        try:
            with psycopg.connect(dsn, row_factory=dict_row) as inspector:
                column = inspector.execute(
                    "SELECT format_type(atttypid, atttypmod) AS t FROM pg_attribute "
                    "WHERE attrelid = 'documents'::regclass AND attname = 'embedding'"
                ).fetchone()
                index = inspector.execute(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE indexname = 'documents_embedding_hnsw_idx'"
                ).fetchone()
            assert column["t"] == "halfvec(3072)"
            assert "halfvec_cosine_ops" in index["indexdef"]

            wide = [1.0] + [0.0] * 3071
            await db.insert_document("wide", wide)
            assert [h["content"] for h in await db.find_similar(wide, 1)] == ["wide"]
        finally:
            await db.close_db()
