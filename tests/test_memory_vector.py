"""Build and inspect the sidecar Qdrant memory experiment."""

import argparse
from collections import Counter

from src.yoshino_life.memory.vector import QdrantMemoryStore, load_memory_documents


def _print_document_counts(documents):
    sources = Counter(doc.source for doc in documents)
    default_sources = Counter(doc.source for doc in documents if doc.default_eligible)
    print("读取记忆文档:", len(documents))
    print("全部来源:", dict(sources))
    print("默认可召回:", dict(default_sources))


def _print_results(results):
    if not results:
        print("没有召回结果。")
        return
    for index, item in enumerate(results, 1):
        source = item.get("source", "")
        memory_type = item.get("memory_type", "")
        status = item.get("status", "")
        subject = item.get("subject", "")
        speaker = item.get("speaker", "")
        date = item.get("date_or_ts", "")
        if source == "daily" and item.get("chunk_count"):
            date = f"{date} / chunk {item.get('chunk_index', 0) + 1}/{item['chunk_count']}"
        detail = " / ".join(part for part in (source, subject, speaker, memory_type, status, date) if part)
        text = (item.get("text") or "").replace("\n", " / ")
        print(
            f"{index}. rerank={item.get('rerank_score', item.get('score', 0)):.4f} "
            f"vector={item.get('vector_score', item.get('score', 0)):.4f} [{detail}]"
        )
        print(f"   {text}")


def main():
    parser = argparse.ArgumentParser(description="芳乃向量记忆旁路实验工具")
    parser.add_argument("query", nargs="?", help="要检索的自然语言查询")
    parser.add_argument("--rebuild", action="store_true", help="读取当前 JSON 并全量重建 Qdrant 索引")
    parser.add_argument("--include-risky", action="store_true", help="兼容参数；不可召回的画像记录已不再写入索引")
    parser.add_argument("--limit", type=int, default=8, help="输出结果数量，默认 8")
    args = parser.parse_args()

    store = QdrantMemoryStore()
    try:
        if args.rebuild:
            documents = load_memory_documents()
            _print_document_counts(documents)
            stats = store.rebuild(documents)
            print("索引完成:", stats)

        if args.query:
            print(f"查询: {args.query}")
            print("范围:", "包含风险画像" if args.include_risky else "默认可信记忆")
            results = store.query(args.query, limit=args.limit, include_risky=args.include_risky)
            if results:
                print("识别:", results[0].get("query_subject"), "/", results[0].get("query_intent"))
            _print_results(results)
        elif not args.rebuild:
            parser.error("请提供查询文本或 --rebuild")
    finally:
        store.close()


if __name__ == "__main__":
    main()
