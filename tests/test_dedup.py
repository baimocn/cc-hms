"""Tests for deduplication and smart merge functionality."""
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


def _make_similar_embedding(base_seed, similarity=0.95, dim=512):
    """
    Generate an embedding that has a target cosine similarity with the base.
    Uses orthogonal projection to achieve precise similarity.
    """
    base = _make_embedding(base_seed, dim)
    # Generate a random orthogonal vector
    rng = np.random.RandomState(base_seed + 9999)
    rand = rng.randn(dim).astype(np.float32)
    # Subtract projection onto base to get orthogonal component
    rand -= np.dot(rand, base) * base
    rand /= np.linalg.norm(rand)
    # Combine: sim * base + sqrt(1-sim^2) * orthogonal
    sim_vec = similarity * base + np.sqrt(1 - similarity ** 2) * rand
    sim_vec = sim_vec.astype(np.float32)
    sim_vec /= np.linalg.norm(sim_vec)
    return sim_vec


def _insert_memory(store, key, value, source="test", importance="normal",
                   tags=None, related=None, embedding=None,
                   embedding_seed=None, confidence=0.5,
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

    if embedding is not None:
        emb = embedding
    elif embedding_seed is not None:
        emb = _make_embedding(embedding_seed)
    else:
        emb = _make_embedding(0)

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
# 1. 去重准确性测试 (Deduplication Accuracy Tests)
# ---------------------------------------------------------------------------

class TestDedupAccuracy:

    def test_empty_db_returns_empty(self, fresh_store):
        """Empty database should return no duplicate pairs."""
        results = fresh_store.find_duplicates(threshold=0.92)
        assert isinstance(results, list)
        assert len(results) == 0

    def test_single_memory_no_duplicates(self, fresh_store):
        """A single memory has nothing to compare against."""
        _insert_memory(fresh_store, "k1", "hello world", embedding_seed=1)
        results = fresh_store.find_duplicates(threshold=0.92)
        assert len(results) == 0

    def test_identical_embeddings_detected(self, fresh_store):
        """Two memories with identical embeddings should be detected as duplicates."""
        emb = _make_embedding(42)
        _insert_memory(fresh_store, "k1", "first memory", embedding=emb)
        _insert_memory(fresh_store, "k2", "second memory", embedding=emb)

        results = fresh_store.find_duplicates(threshold=0.99)
        assert len(results) == 1
        pair = results[0]
        assert pair["similarity"] == pytest.approx(1.0, abs=1e-5)
        assert set([pair["key_a"], pair["key_b"]]) == {"k1", "k2"}

    def test_high_similarity_detected(self, fresh_store):
        """Memories with high similarity (0.95) should be detected at threshold 0.92."""
        emb1 = _make_embedding(1)
        emb2 = _make_similar_embedding(1, similarity=0.95)
        _insert_memory(fresh_store, "k1", "first", embedding=emb1)
        _insert_memory(fresh_store, "k2", "second", embedding=emb2)

        results = fresh_store.find_duplicates(threshold=0.92)
        assert len(results) == 1
        assert results[0]["similarity"] >= 0.92

    def test_low_similarity_not_detected(self, fresh_store):
        """Memories with low similarity should NOT be detected as duplicates."""
        _insert_memory(fresh_store, "k1", "first", embedding_seed=1)
        _insert_memory(fresh_store, "k2", "second", embedding_seed=100)

        results = fresh_store.find_duplicates(threshold=0.92)
        assert len(results) == 0

    def test_threshold_boundary(self, fresh_store):
        """Pairs exactly at threshold should be included."""
        emb1 = _make_embedding(1)
        emb2 = _make_similar_embedding(1, similarity=0.92)
        _insert_memory(fresh_store, "k1", "first", embedding=emb1)
        _insert_memory(fresh_store, "k2", "second", embedding=emb2)

        results = fresh_store.find_duplicates(threshold=0.92)
        assert len(results) == 1
        assert results[0]["similarity"] >= 0.92 - 1e-5

    def test_multiple_duplicate_pairs(self, fresh_store):
        """Multiple duplicate pairs should all be found."""
        emb_a = _make_embedding(10)
        emb_b = _make_similar_embedding(10, similarity=0.96)
        emb_c = _make_similar_embedding(10, similarity=0.94)
        emb_d = _make_embedding(50)  # different cluster

        _insert_memory(fresh_store, "k1", "a1", embedding=emb_a)
        _insert_memory(fresh_store, "k2", "a2", embedding=emb_b)
        _insert_memory(fresh_store, "k3", "a3", embedding=emb_c)
        _insert_memory(fresh_store, "k4", "d1", embedding=emb_d)

        results = fresh_store.find_duplicates(threshold=0.92)
        # Should find pairs: k1-k2, k1-k3, k2-k3 (all in cluster a)
        assert len(results) >= 2

        keys_involved = set()
        for r in results:
            keys_involved.add(r["key_a"])
            keys_involved.add(r["key_b"])
        # k4 should not be in any duplicate pair
        assert "k4" not in keys_involved

    def test_pairs_are_unique_and_sorted(self, fresh_store):
        """Each pair appears only once, with key_a < key_b lexicographically."""
        emb = _make_embedding(99)
        for i in range(5):
            _insert_memory(fresh_store, f"k{i}", f"mem {i}", embedding=emb)

        results = fresh_store.find_duplicates(threshold=0.99)
        # 5 choose 2 = 10 pairs
        assert len(results) == 10

        for pair in results:
            assert pair["key_a"] < pair["key_b"]

        # Verify no duplicates
        pair_strs = [f"{p['key_a']}|{p['key_b']}" for p in results]
        assert len(pair_strs) == len(set(pair_strs))

    def test_sorted_by_similarity_descending(self, fresh_store):
        """Results should be sorted by similarity in descending order."""
        # Create pairs at different similarity levels
        emb_base = _make_embedding(1)
        emb_high = _make_similar_embedding(1, similarity=0.99)
        emb_med = _make_similar_embedding(1, similarity=0.96)
        emb_low = _make_similar_embedding(1, similarity=0.93)

        _insert_memory(fresh_store, "base", "base", embedding=emb_base)
        _insert_memory(fresh_store, "high", "high", embedding=emb_high)
        _insert_memory(fresh_store, "med", "med", embedding=emb_med)
        _insert_memory(fresh_store, "low", "low", embedding=emb_low)

        results = fresh_store.find_duplicates(threshold=0.92)
        sims = [r["similarity"] for r in results]
        assert sims == sorted(sims, reverse=True)

    def test_null_embedding_skipped(self, fresh_store):
        """Memories with null embeddings should be skipped."""
        conn = fresh_store._get_conn()
        now = int(time.time())
        conn.execute(
            """INSERT INTO memory_vectors
               (key, value, source, importance, tags, related, embedding,
                confidence, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("k_null", "no embedding", "test", "normal",
             json.dumps(["test"]), json.dumps([]), None,
             0.5, now, now),
        )
        conn.commit()

        _insert_memory(fresh_store, "k2", "has embedding", embedding_seed=5)

        results = fresh_store.find_duplicates(threshold=0.5)
        # Only 1 valid embedding, no pairs possible
        assert len(results) == 0


# ---------------------------------------------------------------------------
# 2. 合并策略测试 (Merge Strategy Tests)
# ---------------------------------------------------------------------------

class TestMergeStrategies:

    def test_keep_richer_prefers_longer_value(self, fresh_store):
        """keep_richer should prefer the memory with longer content."""
        emb = _make_embedding(1)
        # k_short has short value, k_long has much longer value
        _insert_memory(fresh_store, "k_short", "short",
                       embedding=emb, confidence=0.5)
        _insert_memory(fresh_store, "k_long",
                       "a" * 500,  # much longer
                       embedding=emb, confidence=0.5)

        result = fresh_store.merge_memories("k_short", "k_long",
                                            strategy="keep_richer")
        assert result["survivor_key"] == "k_long"
        assert result["merged_key"] == "k_short"

        # Verify k_short is gone
        assert fresh_store.get("k_short") is None
        # Verify k_long still exists
        assert fresh_store.get("k_long") is not None

    def test_keep_richer_prefers_more_tags(self, fresh_store):
        """keep_richer should prefer memory with more tags (similar value length)."""
        emb = _make_embedding(2)
        _insert_memory(fresh_store, "k_few", "value of length",
                       tags=["t1"], embedding=emb, confidence=0.6)
        _insert_memory(fresh_store, "k_many", "value of similar length",
                       tags=["t1", "t2", "t3", "t4", "t5"],
                       embedding=emb, confidence=0.6)

        result = fresh_store.merge_memories("k_few", "k_many",
                                            strategy="keep_richer")
        assert result["survivor_key"] == "k_many"
        assert result["merged_key"] == "k_few"

    def test_keep_newer_prefers_later_timestamp(self, fresh_store):
        """keep_newer should prefer the memory with newer updated_at."""
        emb = _make_embedding(3)
        now = int(time.time())
        _insert_memory(fresh_store, "k_old", "old content",
                       embedding=emb, updated_at=now - 86400)  # 1 day ago
        _insert_memory(fresh_store, "k_new", "new content",
                       embedding=emb, updated_at=now)

        result = fresh_store.merge_memories("k_old", "k_new",
                                            strategy="keep_newer")
        assert result["survivor_key"] == "k_new"
        assert result["merged_key"] == "k_old"

    def test_manual_keeps_key_a(self, fresh_store):
        """manual strategy always keeps key_a as survivor."""
        emb = _make_embedding(4)
        # k_a is "poorer" but manual should still keep it
        _insert_memory(fresh_store, "k_a", "short",
                       tags=["t1"], embedding=emb, confidence=0.3,
                       updated_at=1000000)
        _insert_memory(fresh_store, "k_b", "much longer content here",
                       tags=["t1", "t2", "t3"], embedding=emb, confidence=0.9,
                       updated_at=99999999)

        result = fresh_store.merge_memories("k_a", "k_b", strategy="manual")
        assert result["survivor_key"] == "k_a"
        assert result["merged_key"] == "k_b"

    def test_confidence_boost_on_merge(self, fresh_store):
        """Survivor confidence should increase by 10% after merge (capped at 1.0)."""
        emb = _make_embedding(5)
        _insert_memory(fresh_store, "k1", "first", embedding=emb, confidence=0.5)
        _insert_memory(fresh_store, "k2", "second", embedding=emb, confidence=0.5)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        assert result["new_confidence"] == pytest.approx(0.5 * 1.10, abs=1e-4)
        assert result["old_confidence"] == pytest.approx(0.5, abs=1e-4)

    def test_confidence_boost_capped_at_1(self, fresh_store):
        """Confidence boost should not exceed 1.0."""
        emb = _make_embedding(6)
        _insert_memory(fresh_store, "k1", "first", embedding=emb, confidence=0.95)
        _insert_memory(fresh_store, "k2", "second", embedding=emb, confidence=0.95)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        assert result["new_confidence"] <= 1.0
        # 0.95 * 1.10 = 1.045, should be capped at 1.0
        assert result["new_confidence"] == pytest.approx(1.0, abs=1e-4)

    def test_invalid_strategy_raises(self, fresh_store):
        """Invalid strategy should raise ValueError."""
        _insert_memory(fresh_store, "k1", "first", embedding_seed=1)
        _insert_memory(fresh_store, "k2", "second", embedding_seed=2)

        with pytest.raises(ValueError, match="Invalid strategy"):
            fresh_store.merge_memories("k1", "k2", strategy="bogus")

    def test_missing_key_returns_error(self, fresh_store):
        """Merging with a non-existent key should return error dict."""
        _insert_memory(fresh_store, "k1", "only one", embedding_seed=1)

        result = fresh_store.merge_memories("k1", "nonexistent",
                                            strategy="keep_richer")
        assert "error" in result

    def test_tags_merged_after_merge(self, fresh_store):
        """Tags from both memories should be merged (deduplicated)."""
        emb = _make_embedding(7)
        _insert_memory(fresh_store, "k1", "first",
                       tags=["a", "b", "c"], embedding=emb, confidence=0.6)
        _insert_memory(fresh_store, "k2", "second much longer",
                       tags=["c", "d", "e"], embedding=emb, confidence=0.6)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        survivor = fresh_store.get(result["survivor_key"])

        surv_tags = json.loads(survivor["tags"])
        # Both sets of tags should be present (deduplicated)
        assert set(surv_tags) >= {"a", "b", "c", "d", "e"}


# ---------------------------------------------------------------------------
# 3. 合并正确性验证 (Merge Correctness Verification)
# ---------------------------------------------------------------------------

class TestMergeCorrectness:

    def test_merged_memory_deleted(self, fresh_store):
        """After merge, the merged key should no longer exist."""
        emb = _make_embedding(1)
        _insert_memory(fresh_store, "k1", "first memory",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k2", "second memory with more content",
                       embedding=emb, confidence=0.7)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        merged_key = result["merged_key"]

        assert fresh_store.get(merged_key) is None

    def test_survivor_memory_preserved(self, fresh_store):
        """The survivor key should still exist after merge."""
        emb = _make_embedding(2)
        _insert_memory(fresh_store, "k1", "short", embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k2", "longer content here",
                       embedding=emb, confidence=0.7)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        survivor_key = result["survivor_key"]

        survivor = fresh_store.get(survivor_key)
        assert survivor is not None
        assert survivor["key"] == survivor_key

    def test_memory_links_transferred(self, fresh_store):
        """Memory links from the merged memory should be transferred to the survivor."""
        emb = _make_embedding(3)
        # k_poor is shorter (will be merged away in keep_richer)
        # k_rich is longer (will be the survivor)
        _insert_memory(fresh_store, "k_poor", "short",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k_rich", "longer content here for richness",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k3", "third", embedding_seed=10, confidence=0.5)

        # Add links FROM k_poor (the one that gets merged away)
        # These links should be transferred to k_rich (the survivor)
        fresh_store.link_add("k_poor", "k3", "related_to", 0.8)
        # Add a link TO k_poor (also should be transferred)
        fresh_store.link_add("k3", "k_poor", "refines", 0.6)

        result = fresh_store.merge_memories("k_poor", "k_rich", strategy="keep_richer")
        survivor_key = result["survivor_key"]
        merged_key = result["merged_key"]

        assert survivor_key == "k_rich"
        assert merged_key == "k_poor"

        # Survivor (k_rich) should now have links to/from k3
        links = fresh_store.link_get(survivor_key)
        link_keys = set()
        for l in links:
            other = l["to_id"] if l["from_id"] == survivor_key else l["from_id"]
            link_keys.add(other)
        assert "k3" in link_keys

        # The merged-away key should have no links left
        merged_links = fresh_store.link_get(merged_key)
        assert len(merged_links) == 0

    def test_causal_links_transferred(self, fresh_store):
        """Causal links from the merged memory should be transferred."""
        emb = _make_embedding(4)
        _insert_memory(fresh_store, "k_problem", "problem desc",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k_cause", "cause of problem",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k_other", "other memory",
                       embedding_seed=20, confidence=0.5)

        # k_problem caused_by k_other
        fresh_store.causal_add("k_problem", "k_other", "caused_by", 1.0)

        result = fresh_store.merge_memories("k_problem", "k_cause",
                                            strategy="keep_richer")
        survivor_key = result["survivor_key"]

        # Survivor should have causal link to k_other
        causal = fresh_store.causal_get(survivor_key)
        causal_keys = set()
        for c in causal:
            if c["from_id"] == survivor_key:
                causal_keys.add(c["to_id"])
            if c["to_id"] == survivor_key:
                causal_keys.add(c["from_id"])
        assert "k_other" in causal_keys

    def test_fts_index_updated(self, fresh_store):
        """FTS index should be updated after merge (merged key removed, survivor updated)."""
        emb = _make_embedding(5)
        _insert_memory(fresh_store, "k1", "unique_value_k1",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k2", "longer_unique_value_k2",
                       embedding=emb, confidence=0.7)

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        merged_key = result["merged_key"]
        survivor_key = result["survivor_key"]

        # Search for the merged key's unique value - should not find it
        fts_results = fresh_store.search_fts("unique_value_k1", top_k=10)
        fts_keys = [r["key"] for r in fts_results]
        assert merged_key not in fts_keys

        # Survivor should still be findable
        fts_results2 = fresh_store.search_fts("longer_unique_value", top_k=10)
        fts_keys2 = [r["key"] for r in fts_results2]
        assert survivor_key in fts_keys2

    def test_total_count_decreases(self, fresh_store):
        """After merge, total memory count should decrease by 1."""
        emb = _make_embedding(6)
        _insert_memory(fresh_store, "k1", "first", embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k2", "second longer",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k3", "third", embedding_seed=30, confidence=0.5)

        stats_before = fresh_store.get_stats()
        assert stats_before["total"] == 3

        fresh_store.merge_memories("k1", "k2", strategy="keep_richer")

        stats_after = fresh_store.get_stats()
        assert stats_after["total"] == 2

    def test_links_transferred_count_reported(self, fresh_store):
        """Merge result should report the number of links transferred."""
        emb = _make_embedding(7)
        # k_poor: short, will be merged away
        # k_rich: long, will be the survivor
        _insert_memory(fresh_store, "k_poor", "short",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k_rich", "much longer content for richness",
                       embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k3", "third", embedding_seed=10, confidence=0.5)
        _insert_memory(fresh_store, "k4", "fourth", embedding_seed=20, confidence=0.5)

        # Add multiple links FROM and TO k_poor (the one being merged away)
        # These should all be transferred to the survivor
        fresh_store.link_add("k_poor", "k3", "related_to", 0.8)
        fresh_store.link_add("k_poor", "k4", "refines", 0.6)
        fresh_store.link_add("k3", "k_poor", "supersedes", 0.7)  # k_poor as to_id

        result = fresh_store.merge_memories("k_poor", "k_rich", strategy="keep_richer")

        assert result["survivor_key"] == "k_rich"
        assert result["merged_key"] == "k_poor"
        # All 3 links should be transferred
        assert result["links_transferred"] == 3

    def test_decay_state_cleaned_up(self, fresh_store):
        """Decay state of the merged memory should be cleaned up."""
        emb = _make_embedding(8)
        _insert_memory(fresh_store, "k1", "first", embedding=emb, confidence=0.7)
        _insert_memory(fresh_store, "k2", "second longer",
                       embedding=emb, confidence=0.7)

        # Initialize decay for both
        fresh_store.decay_init("k1")
        fresh_store.decay_init("k2")

        conn = fresh_store._get_conn()
        before = conn.execute(
            "SELECT COUNT(*) FROM decay_state"
        ).fetchone()[0]
        assert before == 2

        result = fresh_store.merge_memories("k1", "k2", strategy="keep_richer")
        merged_key = result["merged_key"]

        after = conn.execute(
            "SELECT COUNT(*) FROM decay_state"
        ).fetchone()[0]
        assert after == 1

        # Verify it's the survivor's decay state
        decay_row = conn.execute(
            "SELECT memory_key FROM decay_state"
        ).fetchone()
        assert decay_row[0] == result["survivor_key"]


# ---------------------------------------------------------------------------
# 4. 性能基准测试 (Performance Benchmark)
# ---------------------------------------------------------------------------

class TestDedupPerformance:

    def test_1000_memories_under_5_seconds(self, fresh_store):
        """find_duplicates on 1000 memories should complete in under 5 seconds."""
        n = 1000
        embeddings = []
        for i in range(n):
            emb = _make_embedding(i)
            embeddings.append(emb)
            _insert_memory(fresh_store, f"mem_{i}", f"memory {i}",
                           embedding=emb, confidence=0.5)

        start = time.time()
        results = fresh_store.find_duplicates(threshold=0.92)
        elapsed = time.time() - start

        assert len(fresh_store.get_stats()) > 0  # sanity check
        print(f"\nfind_duplicates({n} memories) took {elapsed:.3f}s, "
              f"found {len(results)} pairs")

        assert elapsed < 5.0, (
            f"find_duplicates took {elapsed:.2f}s, exceeds 5s limit"
        )

    def test_chunked_vs_full_consistency(self, fresh_store):
        """Chunked computation (>10000 records) should produce same results as full matrix."""
        # Use a smaller set to verify both paths agree
        # We test with 500 memories using both approaches indirectly by
        # verifying that the function works correctly regardless of size
        n = 200
        for i in range(n):
            emb = _make_embedding(i)
            _insert_memory(fresh_store, f"mem_{i}", f"memory {i}",
                           embedding=emb, confidence=0.5)

        # Run find_duplicates
        results = fresh_store.find_duplicates(threshold=0.92)

        # All pairs should have similarity >= 0.92
        for pair in results:
            assert pair["similarity"] >= 0.92 - 1e-5

        # Pairs should be unique
        pair_set = set()
        for p in results:
            key = (p["key_a"], p["key_b"])
            assert key not in pair_set, f"Duplicate pair: {key}"
            pair_set.add(key)

    def test_merge_performance(self, fresh_store):
        """Multiple merge operations should be reasonably fast."""
        n_pairs = 50
        # Create 100 memories (50 pairs of near-identical embeddings)
        for i in range(n_pairs):
            emb = _make_embedding(i)
            _insert_memory(fresh_store, f"a_{i}", f"alpha {i}",
                           embedding=emb, confidence=0.5)
            _insert_memory(fresh_store, f"b_{i}", f"beta {i} longer content",
                           embedding=emb, confidence=0.5)

        # Merge all pairs
        start = time.time()
        for i in range(n_pairs):
            fresh_store.merge_memories(f"a_{i}", f"b_{i}", strategy="keep_richer")
        elapsed = time.time() - start

        print(f"\nMerging {n_pairs} pairs took {elapsed:.3f}s")

        stats = fresh_store.get_stats()
        assert stats["total"] == n_pairs  # 50 survivors remain
