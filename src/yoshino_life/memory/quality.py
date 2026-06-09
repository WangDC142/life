import re
import time
from datetime import datetime, timedelta

from src.yoshino_life.memory.search import _extract_keywords


JOKE_PATTERNS = [
    "开玩笑",
    "逗你",
    "骗你的",
    "不是认真的",
    "随口说",
    "假如",
    "如果我是",
    "比如",
    "举个例子",
]

TEMPORARY_PATTERNS = [
    "今天",
    "现在",
    "刚才",
    "这会儿",
    "今晚",
    "明天",
    "最近",
    "暂时",
]

RELATIONSHIP_PATTERNS = ["约定", "答应", "和好", "吵架", "道歉", "原谅", "亲近", "承诺"]
EMOTIONAL_PATTERNS = ["难过", "生气", "害怕", "委屈", "开心", "压力", "累", "寂寞", "焦虑"]
PREFERENCE_PATTERNS = ["喜欢", "讨厌", "偏好", "口味", "习惯", "不喜欢", "爱吃", "不爱"]

SEMANTIC_ALIASES = {
    "程序员": "写代码",
    "开发者": "写代码",
    "软件工程师": "写代码",
    "写程序": "写代码",
    "开发软件": "写代码",
    "早睡早起": "早睡",
    "早点睡": "早睡",
    "熬夜": "晚睡",
}


def normalize_text(text):
    text = (text or "").strip()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[，。！？、,.!?~～…]+", "", text)
    for source, target in SEMANTIC_ALIASES.items():
        text = text.replace(source, target)
    return text


def classify_memory_text(text, default_type="user_fact"):
    if not text or not text.strip():
        return "none"
    normalized = normalize_text(text)
    if any(p in normalized for p in JOKE_PATTERNS):
        return "uncertain"
    if any(p in normalized for p in RELATIONSHIP_PATTERNS):
        return "relationship_progress"
    if any(p in normalized for p in EMOTIONAL_PATTERNS):
        return "emotional_event"
    if any(p in normalized for p in PREFERENCE_PATTERNS):
        return "preference"
    return default_type


def memory_status_and_confidence(text, memory_type, confidence=None):
    normalized = normalize_text(text)
    base = float(confidence) if confidence is not None else 0.75
    status = "active"
    if memory_type == "uncertain":
        return "pending", min(base, 0.35)
    if any(p in normalized for p in JOKE_PATTERNS):
        return "pending", min(base, 0.35)
    if any(p in normalized for p in TEMPORARY_PATTERNS) and memory_type in ("user_fact", "preference"):
        return "pending", min(base, 0.55)
    return status, max(0.1, min(0.98, base))


def make_memory_entry(text, memory_type="user_fact", source="chat", confidence=None, weight=None, evidence=""):
    """Create an entry without reinterpreting a type already validated upstream."""
    if not text or not text.strip():
        return None
    memory_type = (memory_type or "user_fact").strip()
    status, conf = memory_status_and_confidence(text, memory_type, confidence)
    now = datetime.now()
    expires_at = None
    if status == "pending" and any(p in normalize_text(text) for p in TEMPORARY_PATTERNS):
        expires_at = (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "id": f"mem_{int(time.time() * 1000)}",
        "type": memory_type,
        "text": text.strip(),
        "source": source,
        "confidence": round(conf, 3),
        "weight": round(float(weight) if weight is not None else min(1.0, conf + 0.05), 3),
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "last_used_at": None,
        "use_count": 0,
        "tags": sorted(_extract_keywords(text))[:8],
        "status": status,
        "evidence": evidence or text.strip(),
        "expires_at": expires_at,
    }


def similarity(a, b):
    a_norm = normalize_text(a)
    b_norm = normalize_text(b)
    if not a_norm or not b_norm:
        return 0.0
    if a_norm == b_norm:
        return 1.0
    if a_norm in b_norm or b_norm in a_norm:
        return 0.86
    a_chars = set(a_norm)
    b_chars = set(b_norm)
    char_score = len(a_chars & b_chars) / max(1, len(a_chars | b_chars))
    a_words = _extract_keywords(a_norm)
    b_words = _extract_keywords(b_norm)
    word_score = len(a_words & b_words) / max(1, len(a_words | b_words)) if a_words or b_words else 0
    return max(char_score, word_score)


def upsert_memory_entry(memory, entry):
    if not entry:
        return None
    entries = memory.setdefault("profile_memories", [])
    candidates = [e for e in entries if e.get("type") == entry.get("type") and e.get("status") != "archived"]
    best = None
    best_score = 0
    for existing in candidates:
        score = similarity(entry["text"], existing.get("text", ""))
        if score > best_score:
            best = existing
            best_score = score
    if best and best_score >= 0.68:
        best["confidence"] = round(min(0.98, max(best.get("confidence", 0.5), entry["confidence"]) + 0.03), 3)
        best["weight"] = round(min(1.0, max(best.get("weight", 0.5), entry["weight"]) + 0.02), 3)
        best["last_seen_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        best["evidence"] = entry.get("evidence") or best.get("evidence", "")
        if best.get("status") == "pending" and entry.get("confidence", 0) >= 0.72:
            best["status"] = "active"
        return best
    entries.append(entry)
    memory["profile_memories"] = entries[-120:]
    return entry


def profile_entries(memory, memory_type=None, status="active", limit=20):
    entries = memory.get("profile_memories", [])
    filtered = [
        e for e in entries
        if (status is None or e.get("status") == status)
        and (memory_type is None or e.get("type") == memory_type)
    ]
    filtered.sort(key=lambda e: (e.get("weight", 0), e.get("confidence", 0), e.get("created_at", "")), reverse=True)
    return filtered[:limit]


def active_profile_texts(memory, memory_type=None, limit=20):
    return [e.get("text", "") for e in profile_entries(memory, memory_type, "active", limit) if e.get("text")]
