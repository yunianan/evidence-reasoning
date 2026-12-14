"""按患者删除 Memory（数据库记录 + 外部文档目录）。

用法：
    python -m memory.forget --patient local-patient --yes
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from memory.documents import EpisodeMemoryDocuments
from memory.store import SqliteEpisodeMemoryStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="删除某位患者的全部周期记忆")
    parser.add_argument("--patient", required=True, help="患者标识（patient_ref）")
    parser.add_argument("--db", type=Path, default=None, help="SQLite 数据库路径")
    parser.add_argument("--docs", type=Path, default=None, help="外部文档根目录")
    parser.add_argument("--yes", action="store_true", help="确认执行删除")
    args = parser.parse_args(argv)

    if not args.yes:
        print("未执行删除：请追加 --yes 确认这是不可恢复的数据删除操作。")
        return 1

    store = SqliteEpisodeMemoryStore(args.db)
    documents = EpisodeMemoryDocuments(args.docs)
    try:
        removed = store.delete_patient(args.patient)
        directory = documents.patient_dir(args.patient)
        if directory.exists():
            shutil.rmtree(directory)
        print(f"已删除数据库记录：{removed} 条")
        print(f"已删除文档目录：{directory}")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
