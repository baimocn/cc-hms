"""
Hermes Hook Helper — 路径自动检测
所有 hooks import 此模块获取路径，无需硬编码。
"""

import sys
from pathlib import Path

# 自动检测：向上查找 vmem 包
# hooks 通常在 ~/.claude/hooks/，vmem 在 ~/.claude/mcp-servers/vmem/
_HOME = Path.home()
_MCP_DIR = _HOME / ".claude" / "mcp-servers"
_DB_PATH = str(_HOME / ".claude" / "memory" / "vmem.db")

# 确保 vmem 可导入
if str(_MCP_DIR) not in sys.path:
    sys.path.insert(0, str(_MCP_DIR))


def get_db_path() -> str:
    """获取 vmem.db 路径。"""
    import os
    env = os.environ.get("HMS_DB_PATH")
    return env if env else _DB_PATH


def get_store():
    """获取 MemoryVectorStore 实例。"""
    from vmem.store import MemoryVectorStore
    return MemoryVectorStore(get_db_path())
