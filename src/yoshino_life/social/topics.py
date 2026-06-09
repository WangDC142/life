import json
import os
import random
import time
from datetime import datetime
import urllib.parse
import urllib.request
import threading as _threading

from src.yoshino_life.config import SOCIAL_CACHE_FILE, SOCIAL_HEADERS, WEIBO_COOKIE

SOCIAL_CACHE = {"updated": "", "items": []}

def load_social_cache():
    global SOCIAL_CACHE
    if os.path.exists(SOCIAL_CACHE_FILE):
        try:
            with open(SOCIAL_CACHE_FILE, 'r', encoding='utf-8') as f:
                SOCIAL_CACHE = json.load(f)
        except Exception:
            SOCIAL_CACHE = {"updated": "", "items": []}


def save_social_cache():
    os.makedirs(os.path.dirname(SOCIAL_CACHE_FILE), exist_ok=True)
    with open(SOCIAL_CACHE_FILE, 'w', encoding='utf-8') as f:
        json.dump(SOCIAL_CACHE, f, ensure_ascii=False, indent=2)


def fetch_social_hot():
    """拉取微博热搜 + 知乎热榜"""
    items = []

    # 1. 微博热搜
    try:
        headers = {**SOCIAL_HEADERS, "Referer": "https://weibo.com/", "Cookie": WEIBO_COOKIE}
        url = "https://weibo.com/ajax/side/hotSearch"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            if data.get("ok") == 1:
                for item in data["data"]["realtime"][:20]:
                    word = item.get("word", "").strip()
                    if word:
                        clean = word.replace("#", "")
                        items.append({
                            "source": "微博",
                            "word": word,
                            "desc": item.get("flag_desc", "热搜"),
                            "link": f"https://s.weibo.com/weibo?q=%23{urllib.parse.quote(clean)}%23",
                            "detail": None,
                            "shown": False
                        })
    except Exception as e:
        print(f"[微博热搜] {e}")

    # 2. 知乎热榜
    try:
        headers = {**SOCIAL_HEADERS, "Referer": "https://www.zhihu.com/hot"}
        url = "https://www.zhihu.com/api/v4/search/top_search/tabs/hot/items"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            for item in data.get("data", []):
                word = item.get("query_display", "").strip()
                if word:
                    items.append({
                        "source": "知乎",
                        "word": word,
                        "desc": "热榜话题",
                        "link": f"https://www.zhihu.com/search?type=content&q={urllib.parse.quote(word)}",
                        "detail": None,
                        "shown": False
                    })
    except Exception as e:
        print(f"[知乎热榜] {e}")

    if items:
        random.shuffle(items)
        SOCIAL_CACHE["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        SOCIAL_CACHE["items"] = items[:30]
        save_social_cache()


def get_social_items(count=2):
    """从缓存取未展示过的条目"""
    items = SOCIAL_CACHE.get("items", [])
    unseen = [i for i in items if not i.get("shown")]
    if not unseen:
        return []
    selected = unseen[:count]
    for s in selected:
        s["shown"] = True
    save_social_cache()
    return selected


def fetch_topic_detail(item):
    """按需爬取单个话题的详情（微博搜推文 / 知乎搜回答摘要）"""
    source = item.get("source", "")
    word = item.get("word", "").replace("#", "")

    try:
        if source == "微博":
            # 微博搜话题推文（按热度排序）
            url = f"https://weibo.com/ajax/statuses/search?q={urllib.parse.quote(word)}&page=1&sort=hot"
            headers = {**SOCIAL_HEADERS, "Referer": "https://weibo.com", "Cookie": WEIBO_COOKIE}
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                texts = []
                for s in data.get("statuses", [])[:3]:
                    t = s.get("text_raw", "") or s.get("text", "")
                    if t:
                        texts.append(t[:100])
                return "; ".join(texts) if texts else None

        elif source == "知乎":
            # 知乎搜回答摘要（按点赞数排序）
            url = f"https://www.zhihu.com/api/v4/search_v3?q={urllib.parse.quote(word)}&type=content&sort=upvote&limit=3"
            headers = {**SOCIAL_HEADERS, "Referer": "https://www.zhihu.com"}
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                excerpts = []
                for d in data.get("data", [])[:3]:
                    ex = d.get("object", {}).get("excerpt", "") or d.get("excerpt", "")
                    if ex:
                        excerpts.append(ex[:120])
                return "; ".join(excerpts) if excerpts else None

    except Exception:
        return None


def start_social_fetcher():
    """后台线程：每 30 分钟刷新热搜缓存"""
    def _loop():
        while True:
            try:
                fetch_social_hot()
            except Exception:
                pass
            time.sleep(1800)

    t = _threading.Thread(target=_loop, daemon=True)
    t.start()
