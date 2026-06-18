import pytest
import shutil
import tempfile
import os
import sys
import sqlite3

# Add vmem to path (package local)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

@pytest.fixture
def tmp_vmem_db(tmp_path):
    """Copy real vmem.db to temp directory for safe migration testing."""
    from vmem.config import DB_PATH
    real_db = DB_PATH
    tmp_db = str(tmp_path / "vmem.db")
    # Checkpoint WAL to flush all pages into main DB file before copying
    conn = sqlite3.connect(real_db)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    shutil.copy2(real_db, tmp_db)
    return tmp_db

@pytest.fixture
def migrated_store(tmp_vmem_db):
    """MemoryVectorStore pointing at temp DB (migrations run on init)."""
    from vmem.store import MemoryVectorStore
    store = MemoryVectorStore(db_path=tmp_vmem_db)
    yield store
    store.close()
