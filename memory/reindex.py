"""从外部文档重建 Memory 数据库。

用法：
    python -m memory.reindex
    python -m memory.reindex --db artifacts/memory/episode_memory.sqlite3
"""

from __future__ import annotations

import argparse
from pathlib import Path

from memory.documents import EpisodeMemoryDocuments
from memory.store import SqliteEpisodeMemoryStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从外部文档重建周期记忆数据库")
    parser.add_argument("--db", type=Path, default=None, help="SQLite 数据库路径")
    parser.add_argument("--docs", type=Path, default=None, help="外部文档根目录")
    args = parser.parse_args(argv)

    documents = EpisodeMemoryDocuments(args.docs)
    store = SqliteEpisodeMemoryStore(args.db)
    try:
        imported = documents.hydrate(store)
        print(f"文档目录：{documents.root}")
        print(f"数据库：{store.db_path}")
        print(f"新导入周期记录：{imported}；数据库现有：{store.count()} 条")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
