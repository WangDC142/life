import re
from datetime import datetime

from sklearn.feature_extraction.text import TfidfVectorizer

def _extract_keywords(text):
    """提取中文关键词（2+字连续字符）用于匹配加分"""
    return set(re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', text))


def conversation_text(entry):
    """Return searchable/readable text for legacy summaries or raw chat turns."""
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return ""
    if "user" in entry or "assistant" in entry:
        parts = []
        user = (entry.get("user") or "").strip()
        assistant = (entry.get("assistant") or "").strip()
        if user:
            parts.append(f"将臣大人：{user}")
        if assistant:
            parts.append(f"芳乃：{assistant}")
        image_caption = (entry.get("image_caption") or "").strip()
        if image_caption:
            parts.append(f"【系统记录：芳乃随后发送了一张图片，图片内容概述：{image_caption}】")
        return "\n".join(parts)
    return entry.get("text", "")


def _parse_time_decay(entry, now):
    """解析条目的天数，返回衰减系数 """
    if isinstance(entry, str):
        return 0.5
    ts_str = entry.get("ts", "")
    if ts_str:
        try:
            t = datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%S")
            return 0.95 ** ((now - t).total_seconds() / 86400)
        except ValueError:
            pass
    # daily_memories 用 day 字段
    day_str = entry.get("day", "")
    if day_str:
        try:
            m = re.match(r'(\d+)月(\d+)日', day_str)
            if m:
                t = datetime(now.year, int(m.group(1)), int(m.group(2)))
                return 0.95 ** ((now - t).total_seconds() / 86400)
        except ValueError:
            pass
    return 0.5  # 无法解析时间，给中等衰减


def _tfidf_search(query, entries, top_n=10, source="memory"):
    """单库 TF-IDF 向量检索"""
    if not entries or not query.strip():
        return []
    try:
        normalized = [(e, conversation_text(e)) for e in entries]
        normalized = [(e, text) for e, text in normalized if text.strip()]
        if not normalized:
            return []
        texts = [text for _, text in normalized]
        vec = TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 3), max_features=2000)
        tfidf_matrix = vec.fit_transform(texts)
        query_vec = vec.transform([query])

        from sklearn.metrics.pairwise import cosine_similarity
        sims = cosine_similarity(query_vec, tfidf_matrix).flatten()

        query_keywords = _extract_keywords(query)
        now = datetime.now()
        results = []
        for i, (e, text) in enumerate(normalized):
            score = sims[i]
            entry_keywords = _extract_keywords(text)
            if len(query_keywords & entry_keywords) >= 2:
                score += 0.15
            score *= _parse_time_decay(e, now)
            results.append((score, text))
        results.sort(key=lambda x: x[0], reverse=True)
        return [{"text": t, "score": s, "source": source} for s, t in results[:top_n] if s > 0.05]
    except Exception:
        return []


def semantic_search(query, summaries=None, daily=None, self_entries=None, top_n=10):
    """Search raw chat turns, daily memories, and Yoshino's self memories."""
    summaries = summaries or []
    daily = daily or []
    self_entries = self_entries or []
    third = max(3, top_n // 3)
    chat_results = _tfidf_search(query, summaries, top_n=third, source="chat")
    daily_results = _tfidf_search(query, daily, top_n=third, source="daily")
    self_results = _tfidf_search(query, self_entries, top_n=third, source="self")
    combined = chat_results + daily_results + self_results
    combined.sort(key=lambda x: x.get("score", 0), reverse=True)
    return combined[:top_n]
