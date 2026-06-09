"""Vector-memory storage, ranking, and runtime prompt retrieval support."""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import threading
import uuid

from src.yoshino_life.config import EMBEDDING_MODEL, MEMORY_DIR, VECTOR_MEMORY_COLLECTION, VECTOR_MEMORY_DIR, VECTOR_MEMORY_ENABLED
from src.yoshino_life.memory.search import conversation_text


DEFAULT_PROFILE_TYPES = {"user_fact", "preference", "relationship_progress"}


@dataclass
class MemoryDocument:
    id: str
    source: str
    text: str
    date_or_ts: str = ""
    memory_type: str = ""
    status: str = ""
    default_eligible: bool = True
    day: str = ""
    chunk_index: int = 0
    chunk_count: int = 0
    subject: str = "mixed"
    speaker: str = ""
    turn_id: str = ""
    retrieval_role: str = "event"


@dataclass
class QueryIntent:
    subject: str = "general"
    intent: str = "general"


def _load_json(filename):
    path = Path(MEMORY_DIR) / filename
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def _document_id(source, identity, text):
    raw = f"{source}|{identity}|{text}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def split_daily_memory_text(text, min_chars=80, max_chars=180):
    """Split readable daily prose into retrieval-sized semantic chunks."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sentences = [part.strip() for part in re.findall(r".+?(?:[。！？；;\n]+|$)", text) if part.strip()]
    units = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            units.append(sentence)
            continue
        pieces = [part.strip() for part in re.findall(r".+?(?:[，、：:,]+|$)", sentence) if part.strip()]
        buffer = ""
        for piece in pieces:
            if buffer and len(buffer) + len(piece) > max_chars:
                units.append(buffer)
                buffer = ""
            while len(piece) > max_chars:
                if buffer:
                    units.append(buffer)
                    buffer = ""
                units.append(piece[:max_chars])
                piece = piece[max_chars:]
            buffer += piece
        if buffer:
            units.append(buffer)

    chunks = []
    current = ""
    for unit in units:
        if current and len(current) + len(unit) > max_chars:
            chunks.append(current)
            current = ""
        current += unit
        if len(current) >= min_chars:
            chunks.append(current)
            current = ""
    if current:
        if chunks and len(chunks[-1]) + len(current) <= max_chars:
            chunks[-1] += current
        else:
            chunks.append(current)
    return chunks


def classify_query_intent(text):
    """Classify retrieval intent without involving the chat model."""
    query = (text or "").strip()
    relationship_markers = ("我们", "约定", "承诺", "告白", "照片", "那天", "聊过", "一起")
    correction_markers = ("撑伞", "误解", "记错", "纠正", "没说过", "梦到")
    preference_markers = ("喜欢", "讨厌", "偏好", "口味", "习惯", "爱吃", "天气")
    life_markers = ("今天", "最近", "在神社", "做了什么", "发生", "生活", "练舞", "上课")

    if any(marker in query for marker in relationship_markers):
        return QueryIntent(subject="relationship", intent="relationship")
    if any(marker in query for marker in correction_markers):
        return QueryIntent(subject="relationship", intent="event")

    if "芳乃" in query or query.startswith("你") or "你的" in query:
        subject = "yoshino"
    elif "将臣大人" in query or query.startswith("我") or "我的" in query:
        subject = "user"
    else:
        subject = "general"

    if any(marker in query for marker in preference_markers):
        intent = "preference"
    elif any(marker in query for marker in life_markers):
        intent = "life"
    else:
        intent = "general"
    return QueryIntent(subject=subject, intent=intent)


def _chat_piece_text(speaker, text):
    prefix = "将臣大人" if speaker == "user" else "芳乃"
    return f"{prefix}：{text.strip()}"


def load_memory_documents():
    """Convert current JSON storage into traceable vector documents."""
    conversation = _load_json("conversation.json")
    profile = _load_json("profile.json")
    life = _load_json("life.json")
    documents = []

    for index, entry in enumerate(conversation.get("turns", conversation.get("summaries", []))):
        if isinstance(entry, dict) and ("user" in entry or "assistant" in entry):
            ts = entry.get("ts", "")
            turn_id = entry.get("id") or f"turn_{index}"
            user_text = (entry.get("user") or "").strip()
            assistant_text = (entry.get("assistant") or "").strip()
            image_caption = (entry.get("image_caption") or "").strip()
            if image_caption:
                assistant_text = "\n".join(part for part in (assistant_text, image_caption) if part)
            if user_text:
                text = _chat_piece_text("user", user_text)
                documents.append(MemoryDocument(
                    id=_document_id("chat", f"{turn_id}:user", text),
                    source="chat",
                    text=text,
                    date_or_ts=ts,
                    memory_type="chat_user_turn",
                    subject="user",
                    speaker="user",
                    turn_id=turn_id,
                    retrieval_role="event",
                ))
            if assistant_text:
                text = _chat_piece_text("assistant", assistant_text)
                documents.append(MemoryDocument(
                    id=_document_id("chat", f"{turn_id}:assistant", text),
                    source="chat",
                    text=text,
                    date_or_ts=ts,
                    memory_type="chat_assistant_turn",
                    subject="yoshino",
                    speaker="assistant",
                    turn_id=turn_id,
                    retrieval_role="event",
                ))
            continue
        text = conversation_text(entry).strip()
        if text:
            documents.append(MemoryDocument(
                id=_document_id("chat", index, text),
                source="chat",
                text=text,
                memory_type="chat_turn",
                subject="mixed",
                retrieval_role="event",
            ))

    for index, entry in enumerate(conversation.get("daily_memories", [])):
        if not isinstance(entry, dict):
            continue
        text = (entry.get("text") or "").strip()
        if not text:
            continue
        day = entry.get("day", "")
        chunks = split_daily_memory_text(text)
        for chunk_index, chunk in enumerate(chunks):
            documents.append(MemoryDocument(
                id=_document_id("daily", f"{day}:{index}:{chunk_index}", chunk),
                source="daily",
                text=chunk,
                date_or_ts=day,
                memory_type="daily_memory_chunk",
                day=day,
                chunk_index=chunk_index,
                chunk_count=len(chunks),
                subject="relationship",
                retrieval_role="event",
            ))

    for index, entry in enumerate(profile.get("profile_memories", [])):
        if not isinstance(entry, dict):
            continue
        text = (entry.get("text") or "").strip()
        if not text:
            continue
        memory_type = entry.get("type", "")
        status = entry.get("status", "")
        if status != "active" or memory_type not in DEFAULT_PROFILE_TYPES:
            continue
        documents.append(MemoryDocument(
            id=_document_id("profile", f"{entry.get('id', index)}:{index}", text),
            source="profile",
            text=text,
            date_or_ts=entry.get("created_at", ""),
            memory_type=memory_type,
            status=status,
            default_eligible=True,
            subject="relationship" if memory_type == "relationship_progress" else "user",
            retrieval_role={
                "user_fact": "fact",
                "preference": "preference",
                "relationship_progress": "relationship",
            }.get(memory_type, "fact"),
        ))

    for index, entry in enumerate(life.get("self_memories", [])):
        if isinstance(entry, dict):
            text = (entry.get("text") or "").strip()
            ts = entry.get("ts", "")
        else:
            text = str(entry).strip()
            ts = ""
        if not text:
            continue
        documents.append(MemoryDocument(
            id=_document_id("self", f"{ts}:{index}", text),
            source="self",
            text=text,
            date_or_ts=ts,
            memory_type="self_memory",
            subject="yoshino",
            retrieval_role="life",
        ))

    return documents


class TextEmbedder:
    def __init__(self, model_name=EMBEDDING_MODEL):
        try:
            from sentence_transformers import SentenceTransformer
        except Exception as exc:
            raise RuntimeError(
                "无法加载 sentence-transformers，请安装 requirements-vector.txt 中的兼容依赖。"
            ) from exc
        self.model = SentenceTransformer(model_name)

    def encode(self, texts):
        return self.model.encode(
            list(texts),
            normalize_embeddings=True,
            show_progress_bar=len(texts) > 10,
        )


class MemoryVectorStore(ABC):
    @abstractmethod
    def rebuild(self, documents):
        raise NotImplementedError

    @abstractmethod
    def query(self, text, limit=8, include_risky=False):
        raise NotImplementedError

    @abstractmethod
    def stats(self):
        raise NotImplementedError

    def close(self):
        pass


class QdrantMemoryStore(MemoryVectorStore):
    def __init__(self, embedder=None, path=VECTOR_MEMORY_DIR, collection=VECTOR_MEMORY_COLLECTION):
        try:
            from qdrant_client import QdrantClient, models
        except ImportError as exc:
            raise RuntimeError("缺少 qdrant-client，请先安装 requirements-vector.txt。") from exc
        self.models = models
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.collection = collection
        self.client = QdrantClient(path=str(self.path))
        self.embedder = embedder or TextEmbedder()

    def rebuild(self, documents):
        documents = list(documents)
        if not documents:
            raise ValueError("没有可建立索引的记忆文档。")
        vectors = self.embedder.encode([doc.text for doc in documents])
        vector_size = len(vectors[0])
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=self.models.VectorParams(size=vector_size, distance=self.models.Distance.COSINE),
        )
        points = [
            self.models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, doc.id)),
                vector=vector.tolist(),
                payload=asdict(doc),
            )
            for doc, vector in zip(documents, vectors)
        ]
        self.client.upsert(collection_name=self.collection, points=points, wait=True)
        return self.stats()

    def reconcile(self, documents):
        """Incrementally make the collection match current JSON documents."""
        documents = list(documents)
        if not documents:
            return self.stats() if self.client.collection_exists(self.collection) else {"total": 0, "default_eligible": 0}
        if not self.client.collection_exists(self.collection):
            return self.rebuild(documents)

        existing = {}
        offset = None
        while True:
            points, offset = self.client.scroll(
                collection_name=self.collection,
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for point in points:
                payload = point.payload or {}
                doc_id = payload.get("id")
                if doc_id:
                    existing[doc_id] = (point.id, payload)
            if offset is None:
                break

        expected = {doc.id: asdict(doc) for doc in documents}
        stale_point_ids = [point_id for doc_id, (point_id, _) in existing.items() if doc_id not in expected]
        changed_docs = [
            doc for doc in documents
            if doc.id not in existing or existing[doc.id][1] != expected[doc.id]
        ]
        if stale_point_ids:
            self.client.delete(
                collection_name=self.collection,
                points_selector=self.models.PointIdsList(points=stale_point_ids),
                wait=True,
            )
        if changed_docs:
            vectors = self.embedder.encode([doc.text for doc in changed_docs])
            points = [
                self.models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, doc.id)),
                    vector=vector.tolist(),
                    payload=asdict(doc),
                )
                for doc, vector in zip(changed_docs, vectors)
            ]
            self.client.upsert(collection_name=self.collection, points=points, wait=True)
        return self.stats()

    def _default_filter(self):
        return self.models.Filter(
            must=[
                self.models.FieldCondition(
                    key="default_eligible",
                    match=self.models.MatchValue(value=True),
                )
            ]
        )

    def query(self, text, limit=8, include_risky=False):
        query_intent = classify_query_intent(text)
        vector = self.embedder.encode([text])[0].tolist()
        query_filter = None if include_risky else self._default_filter()
        candidate_limit = max(limit * 5, 32)
        if hasattr(self.client, "query_points"):
            hits = self.client.query_points(
                collection_name=self.collection,
                query=vector,
                query_filter=query_filter,
                limit=candidate_limit,
                with_payload=True,
            ).points
        else:
            hits = self.client.search(
                collection_name=self.collection,
                query_vector=vector,
                query_filter=query_filter,
                limit=candidate_limit,
                with_payload=True,
            )
        results = []
        for hit in hits:
            result = {"vector_score": hit.score, **(hit.payload or {})}
            result["query_subject"] = query_intent.subject
            result["query_intent"] = query_intent.intent
            result["rerank_score"] = round(hit.score + self._rerank_bonus(result, query_intent), 6)
            result["score"] = result["rerank_score"]
            results.append(result)
        results.sort(key=lambda item: item["rerank_score"], reverse=True)
        return results[:limit]

    @staticmethod
    def _rerank_bonus(item, query_intent):
        subject = item.get("subject", "mixed")
        source = item.get("source", "")
        memory_type = item.get("memory_type", "")
        speaker = item.get("speaker", "")

        if query_intent.subject == "user" and query_intent.intent == "preference":
            if source == "profile" and item.get("retrieval_role") == "preference":
                return 0.20
            if speaker == "user":
                return 0.10
            if source == "daily":
                return -0.03
            if subject == "yoshino":
                return -0.14
        if query_intent.subject == "yoshino" and query_intent.intent in ("preference", "life"):
            if source == "self":
                return 0.18
            if speaker == "assistant":
                return 0.10
            if source == "profile" and subject == "user":
                return -0.16
            if subject == "user":
                return -0.08
        if query_intent.intent == "event":
            if source == "daily":
                return 0.18
            if memory_type == "relationship_progress":
                return 0.08
            if source == "chat":
                return 0.02
        if query_intent.subject == "relationship" or query_intent.intent == "relationship":
            if memory_type == "relationship_progress":
                return 0.15
            if source == "daily":
                return 0.08
            if source == "chat":
                return 0.06
        if source == "profile":
            return 0.02
        if source == "chat":
            return 0.01
        return 0.0

    def stats(self):
        all_count = self.client.count(collection_name=self.collection, exact=True).count
        default_count = self.client.count(
            collection_name=self.collection,
            count_filter=self._default_filter(),
            exact=True,
        ).count
        return {"total": all_count, "default_eligible": default_count}

    def close(self):
        self.client.close()


class RuntimeVectorMemory:
    """Lazy background synchronization and read-only prompt retrieval."""

    def __init__(self, lock=None, enabled=VECTOR_MEMORY_ENABLED):
        self.enabled = bool(enabled)
        self.lock = lock or threading.RLock()
        self.store_lock = threading.Lock()
        self.store = None
        self.ready = False
        self.syncing = False
        self.indexed_count = 0
        self.last_sync_error = ""
        self._requested = False
        self._worker = None

    def schedule_sync(self):
        if not self.enabled:
            return
        with self.lock:
            self._requested = True
            if self._worker and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._sync_loop, daemon=True, name="vector-memory-sync")
            self._worker.start()

    def _sync_loop(self):
        while True:
            with self.lock:
                if not self._requested:
                    self.syncing = False
                    return
                self._requested = False
                self.syncing = True
            try:
                documents = load_memory_documents()
                if self.store is None:
                    store = QdrantMemoryStore()
                    with self.lock:
                        if self.store is None:
                            self.store = store
                        else:
                            store.close()
                with self.store_lock:
                    stats = self.store.reconcile(documents)
                with self.lock:
                    self.indexed_count = stats.get("total", 0)
                    self.ready = True
                    self.last_sync_error = ""
            except Exception as exc:
                with self.lock:
                    self.last_sync_error = str(exc)
                print(f"[VectorMemory] sync failed: {exc}")

    def query(self, text, limit=8):
        if not self.enabled or not self.ready or self.syncing or not text or not text.strip():
            return []
        if not self.store_lock.acquire(blocking=False):
            return []
        try:
            if not self.store:
                return []
            return self.store.query(text, limit=limit)
        except Exception as exc:
            self.last_sync_error = str(exc)
            print(f"[VectorMemory] query failed: {exc}")
            return []
        finally:
            self.store_lock.release()

    def status(self):
        return {
            "enabled": self.enabled,
            "ready": self.ready,
            "syncing": self.syncing,
            "indexed_count": self.indexed_count,
            "last_sync_error": self.last_sync_error,
        }

    def close(self):
        with self.store_lock:
            if self.store:
                self.store.close()
                self.store = None
