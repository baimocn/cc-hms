"""Tests for snapshot export / import functionality."""
import base64
import json
import os
import sqlite3
import time

import numpy as np
import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """Create a brand-new MemoryVectorStore on a temp DB (no seed data)."""
    from vmem.store import MemoryVectorStore

    db_path = str(tmp_path / "fresh_vmem.db")
    store = MemoryVectorStore(db_path=db_path)
    yield store
    store.close()


def _make_embedding(seed=0, dim=512):
    """Generate a deterministic normalized float32 embedding vector."""
    rng = np.random.RandomState(seed)
    vec = rng.randn(dim).astype(np.float32)
    vec /= np.linalg.norm(vec)
    return vec


def _insert_memory(store, key, value, source="test", importance="normal",
                   tags=None, related=None, embedding_seed=0, confidence=0.5,
                   created_at=None, updated_at=None):
    """Insert a memory with a deterministic embedding, bypassing store()."""
    conn = store._get_conn()
    now = int(time.time())
    if created_at is None:
        created_at = now
    if updated_at is None:
        updated_at = now
    if tags is None:
        tags = ["test"]
    if related is None:
        related = []

    emb = _make_embedding(embedding_seed)
    emb_blob = emb.astype(np.float32).tobytes()
    tags_json = json.dumps(tags, ensure_ascii=False)
    related_json = json.dumps(related, ensure_ascii=False)

    conn.execute(
        """INSERT OR REPLACE INTO memory_vectors
           (key, value, source, importance, tags, related, embedding,
            confidence, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (key, value, source, importance, tags_json, related_json, emb_blob,
         confidence, created_at, updated_at),
    )
    # Sync FTS
    conn.execute("DELETE FROM memory_fts WHERE key = ?", (key,))
    tags_str = ",".join(tags) if isinstance(tags, list) else tags
    conn.execute(
        "INSERT INTO memory_fts (key, value, source, tags) VALUES (?, ?, ?, ?)",
        (key, value, source, tags_str),
    )
    conn.commit()
    return emb


# ---------------------------------------------------------------------------
# 1. Export + re-import data integrity
# ---------------------------------------------------------------------------

class TestSnapshotIntegrity:

    def test_export_creates_valid_json(self, fresh_store, tmp_path):
        """snapshot_export produces a valid JSON file with correct structure."""
        _insert_memory(fresh_store, "k1", "hello world", source="user",
                       embedding_seed=1, confidence=0.75)
        _insert_memory(fresh_store, "k2", "goodbye world", source="lesson",
                       embedding_seed=2, confidence=0.85)

        out_path = str(tmp_path / "snap.json")
        result = fresh_store.snapshot_export(out_path)

        assert os.path.exists(out_path)
        assert result["record_count"] == 2
        assert result["path"] == out_path
        assert result["schema_version"] is not None

        with open(out_path) as f:
            data = json.load(f)

        assert "meta" in data
        assert "memory_vectors" in data
        assert "causal_links" in data
        assert "memory_links" in data
        assert "topics" in data
        assert "session_topics" in data

        meta = data["meta"]
        assert "exported_at" in meta
        assert meta["record_count"] == 2
        assert "schema_version" in meta

    def test_export_fields_complete(self, fresh_store, tmp_path):
        """Exported records contain all required fields."""
        _insert_memory(fresh_store, "k1", "test value", source="user",
                       importance="high", tags=["a", "b"],
                       related=["other"], embedding_seed=3,
                       confidence=0.65, created_at=1000, updated_at=2000)

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        with open(out_path) as f:
            data = json.load(f)

        rec = data["memory_vectors"][0]
        assert rec["key"] == "k1"
        assert rec["value"] == "test value"
        assert rec["source"] == "user"
        assert rec["importance"] == "high"
        assert rec["tags"] == json.dumps(["a", "b"], ensure_ascii=False)
        assert rec["related"] == json.dumps(["other"], ensure_ascii=False)
        assert rec["confidence"] == 0.65
        assert rec["created_at"] == 1000
        assert rec["updated_at"] == 2000
        assert rec["embedding_b64"] is not None

    def test_embedding_preserved_lossless(self, fresh_store, tmp_path):
        """Embedding base64 roundtrip preserves exact float32 values."""
        emb_orig = _make_embedding(42)
        _insert_memory(fresh_store, "k1", "test", embedding_seed=42)

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        with open(out_path) as f:
            data = json.load(f)

        emb_b64 = data["memory_vectors"][0]["embedding_b64"]
        emb_decoded = np.frombuffer(base64.b64decode(emb_b64), dtype=np.float32)

        assert emb_decoded.shape == (512,)
        np.testing.assert_array_equal(emb_decoded, emb_orig)

    def test_import_merge_data_integrity(self, fresh_store, tmp_path):
        """After export + import (merge), all records are present and correct."""
        # Populate source store
        _insert_memory(fresh_store, "k1", "alpha", source="user",
                       importance="high", tags=["tag1"],
                       embedding_seed=10, confidence=0.7)
        _insert_memory(fresh_store, "k2", "beta", source="lesson",
                       importance="normal", tags=["tag2", "tag3"],
                       related=["k1"], embedding_seed=20, confidence=0.8)

        # Also add causal link, memory link, topic, session_topic
        fresh_store.causal_add("k1", "k2", "led_to", 0.9)
        fresh_store.link_add("k1", "k2", "related_to", 0.8)

        out_path = str(tmp_path / "snap.json")
        export_result = fresh_store.snapshot_export(out_path)
        assert export_result["record_count"] == 2

        # Create a fresh target store and import
        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            stats = target.snapshot_import(out_path, mode="merge")
            assert stats["imported"] == 2
            assert stats["skipped"] == 0
            assert stats["mode"] == "merge"

            # Verify records
            conn = target._get_conn()
            rows = conn.execute(
                "SELECT key, value, source, importance, confidence FROM memory_vectors ORDER BY key"
            ).fetchall()
            assert len(rows) == 2
            assert rows[0][0] == "k1"
            assert rows[0][1] == "alpha"
            assert rows[0][2] == "user"
            assert rows[0][3] == "high"
            assert rows[0][4] == 0.7
            assert rows[1][0] == "k2"
            assert rows[1][1] == "beta"
            assert rows[1][2] == "lesson"
            assert rows[1][3] == "normal"
            assert rows[1][4] == 0.8

            # Verify embeddings
            emb_row = conn.execute(
                "SELECT embedding FROM memory_vectors WHERE key = 'k1'"
            ).fetchone()
            emb = np.frombuffer(emb_row[0], dtype=np.float32)
            assert emb.shape == (512,)
            np.testing.assert_array_equal(emb, _make_embedding(10))

            emb_row2 = conn.execute(
                "SELECT embedding FROM memory_vectors WHERE key = 'k2'"
            ).fetchone()
            emb2 = np.frombuffer(emb_row2[0], dtype=np.float32)
            np.testing.assert_array_equal(emb2, _make_embedding(20))

            # Verify related field
            related_row = conn.execute(
                "SELECT related FROM memory_vectors WHERE key = 'k2'"
            ).fetchone()
            assert json.loads(related_row[0]) == ["k1"]

            # Verify causal links imported
            causal_count = conn.execute("SELECT COUNT(*) FROM causal_links").fetchone()[0]
            assert causal_count == 1

            # Verify memory links imported
            link_count = conn.execute("SELECT COUNT(*) FROM memory_links").fetchone()[0]
            assert link_count == 1

        finally:
            target.close()

    def test_topics_and_session_topics_preserved(self, fresh_store, tmp_path):
        """Topics and session_topics are correctly exported and imported."""
        _insert_memory(fresh_store, "k1", "topic test", embedding_seed=5)

        # Create a topic with centroid
        centroid = _make_embedding(100)
        topic_id = fresh_store.topic_create("test_topic", centroid)
        fresh_store.topic_add_memory(topic_id, "k1")

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        # Verify export has topic data
        with open(out_path) as f:
            data = json.load(f)

        assert len(data["topics"]) >= 1
        topic = data["topics"][0]
        assert "centroid_b64" in topic
        assert topic["centroid_b64"] is not None

        # Verify centroid is lossless
        centroid_decoded = np.frombuffer(
            base64.b64decode(topic["centroid_b64"]), dtype=np.float32
        )
        np.testing.assert_array_equal(centroid_decoded, centroid)

        assert len(data["session_topics"]) >= 1

        # Import into fresh store
        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target2.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            target.snapshot_import(out_path, mode="merge")
            conn = target._get_conn()

            topic_count = conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
            assert topic_count >= 1

            st_count = conn.execute("SELECT COUNT(*) FROM session_topics").fetchone()[0]
            assert st_count >= 1

            # Verify centroid round-trip
            centroid_blob = conn.execute(
                "SELECT centroid FROM topics WHERE id = ?", (topic_id,)
            ).fetchone()[0]
            if centroid_blob:
                centroid_db = np.frombuffer(centroid_blob, dtype=np.float32)
                np.testing.assert_array_equal(centroid_db, centroid)
        finally:
            target.close()


# ---------------------------------------------------------------------------
# 2. Three import modes
# ---------------------------------------------------------------------------

class TestSnapshotImportModes:

    def test_merge_skips_existing_keys(self, fresh_store, tmp_path):
        """mode=merge: existing keys are preserved, new keys are added."""
        _insert_memory(fresh_store, "k1", "original value", source="user",
                       embedding_seed=1, confidence=0.7, updated_at=1000)

        # Create a snapshot with k1 (different value) and k2 (new)
        snap = {
            "meta": {"exported_at": 123, "record_count": 2, "schema_version": None},
            "memory_vectors": [
                {
                    "key": "k1",
                    "value": "modified value",
                    "source": "other",
                    "importance": "low",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(99).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.3,
                    "created_at": 500,
                    "updated_at": 800,
                },
                {
                    "key": "k2",
                    "value": "new entry",
                    "source": "lesson",
                    "importance": "high",
                    "tags": '["new"]',
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(2).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.9,
                    "created_at": 2000,
                    "updated_at": 3000,
                },
            ],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="merge")
        assert stats["imported"] == 1
        assert stats["skipped"] == 1
        assert stats["mode"] == "merge"

        # k1 should be unchanged
        k1 = fresh_store.get("k1")
        assert k1["value"] == "original value"
        assert k1["source"] == "user"
        assert fresh_store.confidence_get("k1") == 0.7

        # k2 should be present
        k2 = fresh_store.get("k2")
        assert k2 is not None
        assert k2["value"] == "new entry"
        assert k2["source"] == "lesson"
        assert fresh_store.confidence_get("k2") == 0.9

    def test_overwrite_clears_and_replaces(self, fresh_store, tmp_path):
        """mode=overwrite: all existing data is replaced by snapshot."""
        _insert_memory(fresh_store, "k_existing", "should be removed",
                       embedding_seed=1, confidence=0.5)

        snap = {
            "meta": {"exported_at": 123, "record_count": 1, "schema_version": None},
            "memory_vectors": [
                {
                    "key": "k_new",
                    "value": "from snapshot",
                    "source": "imported",
                    "importance": "normal",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(5).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.6,
                    "created_at": 100,
                    "updated_at": 200,
                },
            ],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="overwrite")
        assert stats["imported"] == 1
        assert stats["mode"] == "overwrite"

        # Old key should be gone
        assert fresh_store.get("k_existing") is None

        # New key should be present
        k = fresh_store.get("k_new")
        assert k is not None
        assert k["value"] == "from snapshot"
        assert k["source"] == "imported"

        # Total should be 1
        conn = fresh_store._get_conn()
        total = conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0]
        assert total == 1

    def test_upsert_keeps_newer_record(self, fresh_store, tmp_path):
        """mode=upsert: for existing keys, keep the one with newer updated_at."""
        # Existing record has updated_at = 2000
        _insert_memory(fresh_store, "k1", "old value", source="local",
                       embedding_seed=1, confidence=0.5, updated_at=2000)

        # Snapshot has k1 with updated_at=3000 (newer) and k2 (new)
        # and k3 with updated_at=1000 (older than local's version)
        _insert_memory(fresh_store, "k3", "local newer", source="local",
                       embedding_seed=3, confidence=0.8, updated_at=3000)

        snap = {
            "meta": {"exported_at": 123, "record_count": 3, "schema_version": None},
            "memory_vectors": [
                {
                    "key": "k1",
                    "value": "newer from snapshot",
                    "source": "snapshot",
                    "importance": "high",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(10).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.9,
                    "created_at": 100,
                    "updated_at": 3000,  # newer than local 2000
                },
                {
                    "key": "k2",
                    "value": "brand new",
                    "source": "snapshot",
                    "importance": "normal",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(20).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.6,
                    "created_at": 4000,
                    "updated_at": 4000,
                },
                {
                    "key": "k3",
                    "value": "older from snapshot",
                    "source": "snapshot",
                    "importance": "low",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(30).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.3,
                    "created_at": 50,
                    "updated_at": 1000,  # older than local 3000
                },
            ],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="upsert")
        assert stats["mode"] == "upsert"
        assert stats["imported"] == 1  # k2 is new
        assert stats["overwritten"] == 1  # k1 was replaced (snapshot is newer)
        assert stats["skipped"] == 1  # k3 was skipped (local is newer)

        # k1: snapshot version wins (newer updated_at)
        k1 = fresh_store.get("k1")
        assert k1["value"] == "newer from snapshot"
        assert k1["source"] == "snapshot"
        assert fresh_store.confidence_get("k1") == 0.9

        # k2: brand new
        k2 = fresh_store.get("k2")
        assert k2 is not None
        assert k2["value"] == "brand new"

        # k3: local version wins
        k3 = fresh_store.get("k3")
        assert k3["value"] == "local newer"
        assert k3["source"] == "local"
        assert fresh_store.confidence_get("k3") == 0.8

    def test_invalid_mode_raises(self, fresh_store, tmp_path):
        """Invalid mode string raises ValueError."""
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump({"memory_vectors": []}, f)

        with pytest.raises(ValueError, match="Invalid mode"):
            fresh_store.snapshot_import(snap_path, mode="invalid")


# ---------------------------------------------------------------------------
# 3. Error handling: empty DB, corrupted file, etc.
# ---------------------------------------------------------------------------

class TestSnapshotErrorHandling:

    def test_export_empty_database(self, fresh_store, tmp_path):
        """Exporting an empty database works and produces valid JSON."""
        out_path = str(tmp_path / "empty_snap.json")
        result = fresh_store.snapshot_export(out_path)

        assert result["record_count"] == 0
        assert os.path.exists(out_path)

        with open(out_path) as f:
            data = json.load(f)

        assert data["meta"]["record_count"] == 0
        assert data["memory_vectors"] == []

    def test_import_empty_snapshot(self, fresh_store, tmp_path):
        """Importing an empty snapshot does nothing harmful."""
        snap = {
            "meta": {"exported_at": 123, "record_count": 0, "schema_version": None},
            "memory_vectors": [],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "empty.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="merge")
        assert stats["imported"] == 0
        assert stats["skipped"] == 0

    def test_import_file_not_found(self, fresh_store):
        """Importing a nonexistent file raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            fresh_store.snapshot_import("/nonexistent/path/snap.json")

    def test_import_corrupted_json(self, fresh_store, tmp_path):
        """Importing a corrupted JSON file raises ValueError."""
        bad_path = str(tmp_path / "bad.json")
        with open(bad_path, "w") as f:
            f.write("this is not json {{{")

        with pytest.raises(ValueError, match="Invalid JSON"):
            fresh_store.snapshot_import(bad_path)

    def test_import_missing_memory_vectors_field(self, fresh_store, tmp_path):
        """Importing JSON without memory_vectors field raises ValueError."""
        bad_path = str(tmp_path / "bad2.json")
        with open(bad_path, "w") as f:
            json.dump({"meta": {}, "other": "stuff"}, f)

        with pytest.raises(ValueError, match="missing 'memory_vectors'"):
            fresh_store.snapshot_import(bad_path)

    def test_import_overwrite_into_empty_db(self, fresh_store, tmp_path):
        """overwrite mode works even when the target DB is empty."""
        snap = {
            "meta": {"exported_at": 123, "record_count": 1, "schema_version": None},
            "memory_vectors": [
                {
                    "key": "k1",
                    "value": "test",
                    "source": "test",
                    "importance": "normal",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": base64.b64encode(
                        _make_embedding(1).astype(np.float32).tobytes()
                    ).decode("ascii"),
                    "confidence": 0.5,
                    "created_at": 100,
                    "updated_at": 200,
                },
            ],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="overwrite")
        assert stats["imported"] == 1

        k = fresh_store.get("k1")
        assert k is not None
        assert k["value"] == "test"


# ---------------------------------------------------------------------------
# 4. Post-import: FTS search and vector search work correctly
# ---------------------------------------------------------------------------

class TestSnapshotSearchAfterImport:

    def test_fts_search_works_after_import(self, fresh_store, tmp_path):
        """After import, FTS5 trigram search returns correct results."""
        # Populate and export
        _insert_memory(fresh_store, "k1", "python programming language",
                       source="user", tags=["python", "code"], embedding_seed=1)
        _insert_memory(fresh_store, "k2", "rust systems programming",
                       source="lesson", tags=["rust", "systems"], embedding_seed=2)
        _insert_memory(fresh_store, "k3", "cooking recipes",
                       source="user", tags=["food"], embedding_seed=3)

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        # Import into fresh store
        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            target.snapshot_import(out_path, mode="overwrite")

            # FTS search for "programming" should match k1 and k2
            results = target.search_fts("programming", top_k=10)
            result_keys = {r["key"] for r in results}
            assert "k1" in result_keys
            assert "k2" in result_keys
            assert "k3" not in result_keys

            # FTS search for "cooking" should match k3
            results2 = target.search_fts("cooking", top_k=10)
            result_keys2 = {r["key"] for r in results2}
            assert "k3" in result_keys2
            assert "k1" not in result_keys2

            # FTS search by tag should also work
            results3 = target.search_fts("python", top_k=10)
            result_keys3 = {r["key"] for r in results3}
            assert "k1" in result_keys3

        finally:
            target.close()

    def test_vector_search_works_after_import(self, fresh_store, tmp_path):
        """After import, vector cosine search returns correct results."""
        # Insert three records with known embeddings
        _insert_memory(fresh_store, "k1", "alpha one", embedding_seed=10)
        _insert_memory(fresh_store, "k2", "beta two", embedding_seed=20)
        _insert_memory(fresh_store, "k3", "gamma three", embedding_seed=30)

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        # Import into fresh store
        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            target.snapshot_import(out_path, mode="overwrite")

            # Query with embedding of seed=10 — k1 should be the top result
            query_emb = _make_embedding(10)
            results = target.search(query_emb, top_k=3)

            assert len(results) >= 3
            assert results[0]["key"] == "k1"
            assert results[0]["score"] == pytest.approx(1.0, abs=1e-5)  # identical

            # Scores should be cosine similarities (0-1 range)
            for r in results:
                assert -1.0 <= r["score"] <= 1.0

            # Verify embedding dimension is preserved
            conn = target._get_conn()
            for key in ("k1", "k2", "k3"):
                emb_blob = conn.execute(
                    "SELECT embedding FROM memory_vectors WHERE key = ?", (key,)
                ).fetchone()[0]
                emb = np.frombuffer(emb_blob, dtype=np.float32)
                assert emb.shape == (512,)

        finally:
            target.close()

    def test_fusion_search_works_after_import(self, fresh_store, tmp_path):
        """After import, fusion search (vector + FTS + time + confidence) works."""
        _insert_memory(fresh_store, "k1", "machine learning algorithms",
                       source="lesson", tags=["ml", "ai"], embedding_seed=1,
                       confidence=0.9, updated_at=int(time.time()))
        _insert_memory(fresh_store, "k2", "deep learning neural networks",
                       source="user", tags=["ml", "dl"], embedding_seed=2,
                       confidence=0.7, updated_at=int(time.time()))
        _insert_memory(fresh_store, "k3", "gardening tips flowers",
                       source="user", tags=["garden"], embedding_seed=30,
                       confidence=0.5, updated_at=int(time.time() - 86400 * 365))

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            target.snapshot_import(out_path, mode="overwrite")

            query_emb = _make_embedding(1)  # similar to k1
            results = target.search_fusion(
                query="learning", query_emb=query_emb, top_k=5
            )
            assert len(results) > 0
            # Top result should be relevant (k1 or k2, not k3)
            assert results[0]["key"] in ("k1", "k2")
            assert results[0]["score"] > 0

        finally:
            target.close()


# ---------------------------------------------------------------------------
# 5. Additional edge cases
# ---------------------------------------------------------------------------

class TestSnapshotEdgeCases:

    def test_export_null_embedding(self, fresh_store, tmp_path):
        """Records with NULL embedding are exported correctly."""
        conn = fresh_store._get_conn()
        now = int(time.time())
        conn.execute(
            """INSERT INTO memory_vectors
               (key, value, source, importance, tags, related, embedding,
                confidence, created_at, updated_at)
               VALUES (?, ?, ?, 'normal', '[]', '[]', NULL, 0.5, ?, ?)""",
            ("null_emb", "no embedding", "test", now, now),
        )
        conn.commit()

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        with open(out_path) as f:
            data = json.load(f)

        rec = data["memory_vectors"][0]
        assert rec["key"] == "null_emb"
        assert rec["embedding_b64"] is None

    def test_import_null_embedding(self, fresh_store, tmp_path):
        """Records with NULL embedding import without error."""
        snap = {
            "meta": {"exported_at": 123, "record_count": 1, "schema_version": None},
            "memory_vectors": [
                {
                    "key": "null_emb",
                    "value": "no embedding",
                    "source": "test",
                    "importance": "normal",
                    "tags": "[]",
                    "related": "[]",
                    "embedding_b64": None,
                    "confidence": 0.5,
                    "created_at": 100,
                    "updated_at": 200,
                },
            ],
            "causal_links": [],
            "memory_links": [],
            "topics": [],
            "session_topics": [],
        }
        snap_path = str(tmp_path / "snap.json")
        with open(snap_path, "w") as f:
            json.dump(snap, f)

        stats = fresh_store.snapshot_import(snap_path, mode="merge")
        assert stats["imported"] == 1

        rec = fresh_store.get("null_emb")
        assert rec is not None
        assert rec["value"] == "no embedding"

    def test_schema_version_in_meta(self, fresh_store, tmp_path):
        """Exported meta includes correct schema version from schema_migrations."""
        out_path = str(tmp_path / "snap.json")
        result = fresh_store.snapshot_export(out_path)

        assert result["schema_version"] is not None
        # Latest migration should be 013
        assert "013" in result["schema_version"]

        with open(out_path) as f:
            data = json.load(f)
        assert data["meta"]["schema_version"] == result["schema_version"]

    def test_roundtrip_with_causal_chain(self, fresh_store, tmp_path):
        """Causal chain closure_table is correctly rebuilt after import."""
        _insert_memory(fresh_store, "a", "a event", embedding_seed=1)
        _insert_memory(fresh_store, "b", "b event", embedding_seed=2)
        _insert_memory(fresh_store, "c", "c event", embedding_seed=3)

        fresh_store.causal_add("a", "b", "led_to")
        fresh_store.causal_add("b", "c", "led_to")

        # Verify closure table has transitive a->c
        chain = fresh_store.causal_chain("c", max_depth=5)
        chain_keys = {r["key"] for r in chain}
        assert "a" in chain_keys  # transitive
        assert "b" in chain_keys  # direct

        out_path = str(tmp_path / "snap.json")
        fresh_store.snapshot_export(out_path)

        from vmem.store import MemoryVectorStore
        target_path = str(tmp_path / "target.db")
        target = MemoryVectorStore(db_path=target_path)
        try:
            target.snapshot_import(out_path, mode="overwrite")

            # Causal chain should still work (closure_table rebuilt)
            chain2 = target.causal_chain("c", max_depth=5)
            chain_keys2 = {r["key"] for r in chain2}
            assert "a" in chain_keys2
            assert "b" in chain_keys2
        finally:
            target.close()

    def test_exported_at_timestamp(self, fresh_store, tmp_path):
        """The exported_at timestamp is recent and an integer."""
        out_path = str(tmp_path / "snap.json")
        before = int(time.time())
        result = fresh_store.snapshot_export(out_path)
        after = int(time.time())

        assert isinstance(result["path"], str)
        # Check meta in file
        with open(out_path) as f:
            data = json.load(f)
        ts = data["meta"]["exported_at"]
        assert isinstance(ts, int)
        assert before - 1 <= ts <= after + 1
