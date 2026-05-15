import json
import os
import re
import time
import random
import threading
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from openai import OpenAI
from sklearn.feature_extraction.text import TfidfVectorizer
import numpy as np

app = Flask(__name__, static_folder='.')


@app.after_request
def add_cors_headers(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return response


API_KEY = "sk-ed5d11b2d3fb4ddcb7acdf46eb3b41f8"
BASE_URL = "https://api.deepseek.com"
MODEL_NAME = "deepseek-v4-pro"

PERSONA_FILE = "yoshino_persona.txt"
MEMORY_FILE = "yoshino_memory.json"

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

ai_lock = threading.Lock()
last_self_snapshot = time.time()  # 定时生活快照计时器

# ========== 微博热搜 + 知乎热榜 ==========
import urllib.request
import urllib.parse
import threading as _threading

SOCIAL_CACHE_FILE = "social_cache.json"
SOCIAL_CACHE = {"updated": "", "items": []}
SOCIAL_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0"
}
WEIBO_COOKIE = "XSRF-TOKEN=8f2ToQhEGA_ICHIP7m_ANhBA; SCF=Aju7Gd_3bzzJ8R-d4KjEGSwUXk7uOT_A4Un0gJzwWomYa_fX26thybfyqa7S4w-ceSgwn0TQ6thcC6b6TwHn4Xw.; SUB=_2A25HATiuDeRhGeFK7VYZ9ivLwz-IHXVkfzRmrDV8PUNbmtANLWr-kW9NQvGzD2ftv1zi3QmgqlOnCuPTKxtWFdQ0; SUBP=0033WrSXqPxfM725Ws9jqgMF55529P9D9WhdN3x_.0QCBfkRufif93kr5JpX5KzhUgL.FoMXSoBRSo-N1he2dJLoIpRLxKML12-L12zLxK.L1h2L1KeLxK-L1hqLBoilPcYt; WBPSESS=q93jtNaJV_9UuQMNTwgngvSGqG0LinAx5d1jglp_TbwgNnAn8cUKEl_LwbudobsTJS8Qx8q4isYEJQrBQorXTZTEQ2ip93y_wE3oLKACYcIAIWSM2ky28TfbPpZsnzngkYvLJBtMCwgJcM2Q0ObEYg=="


def load_social_cache():
    global SOCIAL_CACHE
    if os.path.exists(SOCIAL_CACHE_FILE):
        try:
            with open(SOCIAL_CACHE_FILE, 'r', encoding='utf-8') as f:
                SOCIAL_CACHE = json.load(f)
        except Exception:
            SOCIAL_CACHE = {"updated": "", "items": []}


def save_social_cache():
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


load_social_cache()

# ========== 虚拟时间 ==========
GAME_START_REAL = datetime.now()


def get_game_time():
    """返回 (date_str, hour, minute, time_str) — 同步现实时间"""
    now = datetime.now()
    date_str = now.strftime("%m月%d日")
    game_hour = now.hour
    game_minute = now.minute
    time_str = f"{game_hour:02d}:{game_minute:02d}"
    return date_str, game_hour, game_minute, time_str


def time_of_day(hour):
    if 5 <= hour < 7: return "清晨"
    if 7 <= hour < 9: return "早晨"
    if 9 <= hour < 12: return "上午"
    if 12 <= hour < 14: return "中午"
    if 14 <= hour < 17: return "下午"
    if 17 <= hour < 19: return "傍晚"
    if 19 <= hour < 22: return "晚上"
    return "深夜"


# ========== 情绪动力学 ==========
MOOD_DYNAMICS = {
    "惊吓": {"rise": 0.85, "fall": 0.50},
    "生气": {"rise": 0.80, "fall": 0.25},
    "害羞": {"rise": 0.55, "fall": 0.40},
    "担心": {"rise": 0.45, "fall": 0.30},
    "焦虑": {"rise": 0.35, "fall": 0.20},
    "低落": {"rise": 0.40, "fall": 0.30},
    "寂寞": {"rise": 0.35, "fall": 0.35},
    "期待": {"rise": 0.50, "fall": 0.45},
    "开心": {"rise": 0.50, "fall": 0.45},
    "满足": {"rise": 0.35, "fall": 0.35},
    "温暖": {"rise": 0.30, "fall": 0.25},
    "疲惫": {"rise": 0.40, "fall": 0.55},
    "平静": {"rise": 0.40, "fall": 0.40},
}

# ========== 芳乃的生活引擎 ==========
class YoshinoEngine:
    def __init__(self):
        self.stress = 35
        self.energy = 45
        self.mood = "平静"
        self.mood_counter = 0
        self.loneliness = 30
        self.activity = "清扫神社落叶"
        self.last_contact = time.time()
        self.last_event_time = time.time()
        self.last_proactive = time.time()
        self.recent_events = []
        self.pending_event = None  # 当前等待分享的事件

    def _update_activity(self, game_hour):
        """根据游戏时段切换芳乃当前活动"""
        activity_map = [
            (5, 6, ["起床洗漱", "换巫女服"]),
            (6, 7, ["清扫神社落叶", "晨练薙刀", "向神明祈祷"]),
            (7, 8, ["吃茉子做的早饭", "换校服准备上学"]),
            (8, 12, ["在学校上课", "课间休息", "偷偷看时尚杂志"]),
            (12, 13, ["吃午饭", "和同学一起便当", "午休"]),
            (13, 15, ["在学校上课", "参加社团活动"]),
            (15, 17, ["放学回神社", "换巫女服", "清点护身符"]),
            (17, 19, ["练习神乐舞", "核对香油钱", "处理神社事务"]),
            (19, 22, ["吃晚饭", "洗澡", "看恋爱小说", "研究智能手机", "刷微博热搜看看大家在聊什么"]),
            (22, 24, ["就寝中"]),
            (0, 5, ["就寝中"]),
        ]
        for start, end, acts in activity_map:
            if start <= game_hour < end:
                new_activity = random.choice(acts)
                if new_activity != self.activity:
                    self.activity = new_activity
                return
        self.activity = "就寝中"

    def tick(self):
        """每次轮询时调用，推进生活模拟。返回 None 或 (event_desc, ai_prompt, urgency)"""
        now = time.time()

        # 0. 更新当前活动
        _, game_hour, _, _ = get_game_time()
        self._update_activity(game_hour)

        # 1. 自然状态变化

        # 疲劳：白天缓慢消耗，夜间恢复（降低每次变化幅度，适配现实时间 5s/poll）
        if 6 <= game_hour < 22:
            self.energy = max(10, self.energy - random.uniform(0, 0.02))
        else:
            self.energy = min(100, self.energy + random.uniform(0.02, 0.05))

        # 寂寞值：随时间逐渐升高（约6小时达到可触发点），有人互动时重置
        idle_hours = (now - self.last_contact) / 3600
        self.loneliness = min(95, 15 + idle_hours * 12)

        # stress 和 mood 不由引擎随机修改，完全由 AI 在对话中设定

        # 2. 随机事件生成（每 30-120 分钟可能发生一件事）
        elapsed = now - self.last_event_time
        if elapsed > random.uniform(1800, 7200):
            self.last_event_time = now
            event = self._generate_event(game_hour)
            if event:
                self.recent_events.append(event)
                if len(self.recent_events) > 20:
                    self.recent_events = self.recent_events[-20:]
                return event

        # 3. 即使没有事件，高寂寞也可能触发（概率降低，适配现实时间）
        if self.loneliness > 65 and random.random() < 0.05:
            return ("想念涌上心头", "你感到有些寂寞，想主动找将臣大人说说话。请根据你现在的心情自然地发一条消息。", 50)

        return None

    def _generate_event(self, game_hour):
        """根据当前时间生成一个生活事件"""
        tod = time_of_day(game_hour)

        # 事件库：(描述, AI生成提示, 紧急度/分享欲)
        pools = {
            "清晨": [
                ("神社的落叶比平时多，扫了很久", "你早上扫了很久的落叶，手臂有点酸。想和将臣大人小小抱怨一下，但又不希望他担心。", 40),
                ("晨练薙刀时想到了一个改进的动作", "晨练时薙刀技术进步了一点，心里很高兴。想和将臣大人分享这份小小的成就感。", 45),
                ("看到朝阳照在神社的屋顶上很美", "清晨的景色很美，你突然想到如果能和将臣大人一起看就好了。想分享这一刻。", 55),
            ],
            "早晨": [
                ("茉子今天做了特别好吃的早餐", "茉子做了你最爱吃的菜，你想告诉将臣大人，并说'下次也想让您尝尝'。", 50),
                ("上学路上看到一只可爱的小猫", "路上遇到小猫让你心情变好，想和将臣大人分享这份小确幸。", 45),
                ("今天要考试，有点紧张", "学校今天有小测验，你有些紧张。想找将臣大人求一点鼓励。", 55),
            ],
            "上午": [
                ("课间同学在讨论你没听过的流行话题", "同学们在聊你不懂的东西，你有点不知所措。想和将臣大人说说这份小孤单。", 45),
                ("老师表扬了你的作业", "被老师夸奖了很开心，第一个想告诉的人就是将臣大人。", 50),
                ("窗外下起了小雨", "下雨了，你担心将臣大人有没有带伞。想关心他一下。", 60),
            ],
            "中午": [
                ("和同学们一起吃便当很开心", "午饭时同学们聊得很开心，你想把这份日常的幸福感分享给将臣大人。", 40),
                ("茉子做的便当里有你喜欢的菜", "打开便当发现茉子做了惊喜，好吃的想让人分享。", 45),
                ("午休时偷偷想了将臣大人一下", "午休安静下来，突然有点想他。想悄悄发一条消息。", 60),
            ],
            "下午": [
                ("放学路上经过商店街，看到有趣的店铺", "放学路上看到一家新开的店，觉得将臣大人会喜欢。想告诉他。", 50),
                ("回到神社发现香油钱比平时多", "神社今天香火不错，你想和将臣大人分享这份小小的成就感。", 40),
                ("练习神乐舞时不小心踩到了袖子", "练舞出了个小糗事，又好气又好笑。想和将臣大人分享。", 55),
            ],
            "傍晚": [
                ("夕阳很美，适合坐在神社台阶上看", "夕阳把神社染成金色，你想到了将臣大人。想分享这份宁静的美丽。", 55),
                ("清点护身符发现少了一个，找了半天", "小事让你有点懊恼。想和将臣大人说说，听他安慰两句。", 50),
                ("茉子问起'将臣大人最近怎么样'", "被人问起恋人让你害羞又甜蜜。想把这份心情告诉将臣大人。", 60),
            ],
            "晚上": [
                ("看恋爱小说被感动到了", "读到一段特别动人的情节，让你想到了自己和将臣大人。想和他说说心里话。", 55),
                ("想用手机查东西但是又不会操作", "又被智能手机难住了，有点受挫。想求助将臣大人。", 65),
                ("今天一整天都没和将臣大人说话", "一整天没联系，你感到很寂寞。想主动找他。", 70),
                ("泡澡时回顾了今天发生的事", "夜深人静，回想今天发生的事，觉得有他在就好了。想说些温柔的话。", 60),
                # 微博/知乎相关
                ("刷微博看到一条很有意思的热搜", "你在微博上刷到一条热搜，话题很有趣。你想和将臣大人分享，看看他怎么想。", 45),
                ("在知乎上看到一个让人好奇的问题", "知乎热榜上有个问题引起了你的兴趣，你想要问问将臣大人的看法。", 40),
                ("微博和知乎今天都在讨论同一件事", "今天大家都在讨论同一个话题，你有点好奇将臣大人那边是不是也在聊这个。", 50),
            ],
            "深夜": [
                ("该睡了但有点睡不着", "夜深了有点失眠，心里有点不安。想听将臣大人说一句晚安。", 65),
                ("明天有很多事要做，提前焦虑", "想起明天的安排有点压力。想找将臣大人说说话缓解一下。", 50),
            ],
        }

        events = pools.get(tod, pools["晚上"])

        # 过滤掉太频繁的事件类型
        if len(self.recent_events) >= 3:
            recent_descs = {e[0] for e in self.recent_events[-3:]}
            available = [e for e in events if e[0] not in recent_descs]
            if available:
                events = available

        return random.choice(events) if events else None

    def should_message(self, event_urgency):
        """判定芳乃是否决定发消息（害羞过滤器）"""
        now = time.time()
        idle_hours = (now - self.last_contact) / 3600

        # 计算冲动值
        urge = (
            event_urgency * 0.45 +
            self.loneliness * 0.30 +
            (100 - self.energy) * 0.10 +
            idle_hours * 0.15
        )

        # 害羞系数：芳乃有时会犹豫
        shyness = 0.25

        # 阈值判定
        threshold = 35
        if urge > threshold and random.random() > shyness:
            # 冷却：至少间隔 2 小时
            if now - self.last_proactive > 7200:
                return True
        return False


engine = YoshinoEngine()


# ========== 数据加载 ==========
def load_data():
    persona_file = PERSONA_FILE
    memory_file = MEMORY_FILE
    with open(persona_file, 'r', encoding='utf-8') as f:
        persona = f.read()
    if os.path.exists(memory_file):
        with open(memory_file, 'r', encoding='utf-8') as f:
            memory = json.load(f)
    else:
        memory = {"stats": {"stress": 50, "energy": 60}, "summaries": [], "user_facts": []}

    needs_save = False
    for key in ["user_facts", "daily_memories", "inner_goals", "pending_messages", "self_memories"]:
        if key not in memory:
            memory[key] = []
            needs_save = True

    # 向后兼容：旧格式 summaries（纯文本列表）→ 对象格式
    summaries = memory.get("summaries", [])
    if summaries and isinstance(summaries[0], str):
        memory["summaries"] = [
            {"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
            for s in summaries
        ]
        needs_save = True

    # 清理废弃键
    for old_key in ["chat_memories", "memory_entries"]:
        if old_key in memory:
            del memory[old_key]
            needs_save = True

    # 修复后立即写回磁盘，防止文件与内存不一致
    if needs_save:
        data = {
            "stats": memory.get("stats", {"stress": 50, "energy": 60}),
            "summaries": memory["summaries"][-100:],
            "daily_memories": memory["daily_memories"][-30:],
            "user_facts": memory["user_facts"][-20:],
            "inner_goals": memory["inner_goals"][-5:],
            "pending_messages": memory["pending_messages"],
            "self_memories": memory["self_memories"][-300:],
            "last_interaction": memory.get("last_interaction",
                datetime.now().strftime("%Y-%m-%d %H:%M"))
        }
        with open(memory_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)

    return persona, memory


def save_data(stats, summaries):
    data = {
        "stats": stats,
        "summaries": summaries[-100:],
        "daily_memories": memory.get("daily_memories", [])[-30:],
        "user_facts": memory.get("user_facts", [])[-20:],
        "inner_goals": memory.get("inner_goals", [])[-5:],
        "pending_messages": memory.get("pending_messages", []),
        "self_memories": memory.get("self_memories", [])[-300:],
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    with open(MEMORY_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def save_memory(reply, memory_summary):
    """用 AI 生成的摘要保存记忆（fallback 截断前40字）"""
    date_str, game_hour, _, _ = get_game_time()
    tod = time_of_day(game_hour)
    summary = memory_summary if memory_summary and memory_summary.strip() else reply[:40]
    entry_text = f"{date_str} {tod}：{summary}"
    memory["summaries"].append({
        "text": entry_text,
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    })
    save_data({"stress": engine.stress, "energy": engine.energy}, memory["summaries"])


def add_user_fact(fact):
    """追加用户信息，简单去重（关键词交集 > 1 视为重复）"""
    if not fact or not fact.strip():
        return
    fact = fact.strip()
    existing = memory.get("user_facts", [])
    # 提取关键词（长度为2+的连续中文字符或英文单词）
    import re as _re
    new_words = set(_re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', fact))
    for old in existing:
        old_words = set(_re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', old))
        if len(new_words & old_words) >= 2:
            return  # 视为重复，跳过
    existing.append(fact)
    memory["user_facts"] = existing[-20:]


def handle_goal_update(goal_update):
    """解析 goal_update 字段，处理目标的增删"""
    if not goal_update or not goal_update.strip():
        return
    goals = memory.get("inner_goals", [])
    update = goal_update.strip()
    if update.startswith("add:"):
        # add:目标内容|[分类]
        content = update[4:].strip()
        nature = "私心"
        if "|[" in content:
            content, nature = content.split("|[", 1)
            nature = nature.rstrip("]")
        goals.append({"goal": content, "nature": nature, "since": datetime.now().strftime("%Y-%m-%d")})
    elif update.startswith("done:"):
        # done:完整目标文本
        target = update[5:].strip()
        goals = [g for g in goals if g.get("goal", "") != target]
    memory["inner_goals"] = goals[-5:]


def compress_memories():
    """当 summaries 超过 20 条，将最早那天的条目压缩为一条 daily_memory"""
    summaries = memory.get("summaries", [])
    if len(summaries) <= 20:
        return

    # 按日期分组（summaries 现在是对象格式）
    day_groups = {}
    for s in summaries:
        text = s["text"] if isinstance(s, dict) else s
        m = re.match(r'(\d+月\d+日)', text)
        if m:
            day_key = m.group(1)
            day_groups.setdefault(day_key, []).append(text)

    if not day_groups:
        return

    oldest_day = min(day_groups.keys(), key=lambda d: tuple(map(int, re.findall(r'\d+', d))))
    to_compress = day_groups[oldest_day]
    daily = memory.get("daily_memories", [])

    # 如果这一天已有 daily_memory，把旧文本也加进来一起重新压缩
    existing_text = ""
    for d in daily:
        if d.get("day") == oldest_day:
            existing_text = d["text"]
            daily.remove(d)
            break

    items = "\n".join(to_compress)
    if existing_text:
        items = existing_text + "\n" + items

    compress_prompt = (
        "将以下同一天的多条对话摘要合并为一条日记式总结，40-120字，从芳乃视角，语气自然。"
        "只输出总结文本，不要加D前缀，不要加引号：\n" + items
    )

    msgs = [
        {"role": "system", "content": "你是朝武芳乃，正在写日记。把同一天的事总结成一句完整的话，40-60字。只输出这句话。"},
        {"role": "user", "content": compress_prompt}
    ]

    try:
        result = call_ai(msgs, expect_json=False, enable_thinking=False, endpoint="compress")
        if result and isinstance(result, str) and result.strip():
            text = result.strip()[:80]
            daily.append({"day": oldest_day, "text": f"{oldest_day}：{text}"})
            memory["daily_memories"] = daily[-30:]
            # 从 summaries 中移除已压缩的条目
            memory["summaries"] = [
                s for s in summaries
                if (s["text"] if isinstance(s, dict) else s) not in to_compress
            ]
    except Exception:
        pass  # 压缩失败不阻塞，下次 poll 重试


def robust_json_decode(text):
    try:
        start = text.find('{')
        end = text.rfind('}') + 1
        if start == -1 or end == 0:
            return None
        json_str = text[start:end]

        def fix_newlines(match):
            return match.group(0).replace('\n', '\\n').replace('\r', '\\r')

        json_str = re.sub(r'":\s*"(.*?)"', fix_newlines, json_str, flags=re.DOTALL)
        json_str = re.sub(r'[\x00-\x1F\x7F]', '', json_str)
        return json.loads(json_str)
    except Exception:
        return None


AI_LOG_FILE = "ai_log.jsonl"
AI_LOG_MAX = 200


def _log_ai(endpoint, data):
    """追加 AI 原始返回到 JSONL 日志"""
    try:
        entry = json.dumps({
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "endpoint": endpoint,
            "raw": data
        }, ensure_ascii=False)
        lines = []
        if os.path.exists(AI_LOG_FILE):
            with open(AI_LOG_FILE, 'r', encoding='utf-8') as f:
                lines = [l.strip() for l in f if l.strip()]
        lines.append(entry)
        lines = lines[-AI_LOG_MAX:]
        with open(AI_LOG_FILE, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    except Exception:
        pass


def call_ai(messages, expect_json=True, enable_thinking=True, endpoint=""):
    for attempt in range(2):
        try:
            temp_messages = messages.copy()
            if expect_json:
                temp_messages[-1] = {
                    "role": temp_messages[-1]["role"],
                    "content": temp_messages[-1]["content"] + " (请严格以JSON格式输出，不要有额外文字)"
                }

            kwargs = dict(model=MODEL_NAME, messages=temp_messages, timeout=30)
            if enable_thinking:
                kwargs["extra_body"] = {"thinking": {"type": "enabled"}}

            response = client.chat.completions.create(**kwargs)
            content = response.choices[0].message.content

            if expect_json:
                res = robust_json_decode(content)
                if res:
                    _log_ai(endpoint, res)
                    return res
            else:
                _log_ai(endpoint, {"text": content})
                return content
        except Exception as e:
            if attempt == 1:
                print(f"[API错误] {e}")
            time.sleep(1)
    return None


# ========== 语义记忆检索 ==========

def _extract_keywords(text):
    """提取中文关键词（2+字连续字符）用于匹配加分"""
    return set(re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', text))


def _parse_time_decay(entry, now):
    """解析条目的天数，返回衰减系数 """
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


def _tfidf_search(query, entries, top_n=10):
    """单库 TF-IDF 向量检索"""
    if not entries or not query.strip():
        return []
    try:
        texts = [e["text"] for e in entries]
        vec = TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 3), max_features=2000)
        tfidf_matrix = vec.fit_transform(texts)
        query_vec = vec.transform([query])

        from sklearn.metrics.pairwise import cosine_similarity
        sims = cosine_similarity(query_vec, tfidf_matrix).flatten()

        query_keywords = _extract_keywords(query)
        now = datetime.now()
        results = []
        for i, e in enumerate(entries):
            score = sims[i]
            entry_keywords = _extract_keywords(e["text"])
            if len(query_keywords & entry_keywords) >= 2:
                score += 0.15
            score *= _parse_time_decay(e, now)
            results.append((score, e["text"]))
        results.sort(key=lambda x: x[0], reverse=True)
        return [{"text": t, "score": s} for s, t in results[:top_n] if s > 0.05]
    except Exception:
        return []


def semantic_search(query, summaries=None, daily=None, self_entries=None, top_n=10):
    """三库语义检索：对话记忆 + 长期记忆 + 自我记忆，按比例合并"""
    summaries = summaries or []
    daily = daily or []
    self_entries = self_entries or []
    third = max(3, top_n // 3)
    chat_results = _tfidf_search(query, summaries, top_n=third)
    daily_results = _tfidf_search(query, daily, top_n=third)
    self_results = _tfidf_search(query, self_entries, top_n=third)
    combined = chat_results + daily_results + self_results
    combined.sort(key=lambda x: x.get("score", 0), reverse=True)
    return combined[:top_n]


# ========== 系统提示构建 ==========
persona, memory = load_data()


def build_system_prompt(user_query=None):
    _, game_hour, _, time_str = get_game_time()
    tod = time_of_day(game_hour)

    # 语义检索：有用户消息时三库搜索，否则回退最近 10 条摘要
    summaries = memory.get("summaries", [])
    daily = memory.get("daily_memories", [])
    self_entries = memory.get("self_memories", [])
    if user_query and (summaries or daily or self_entries):
        relevant = semantic_search(user_query, summaries=summaries, daily=daily, self_entries=self_entries, top_n=10)
        if relevant:
            summaries_text = "\n".join(r["text"] for r in relevant)
        else:
            summaries_text = "\n".join(s["text"] for s in summaries[-10:]) if summaries else ""
    else:
        summaries_text = "\n".join(s["text"] for s in summaries[-10:]) if summaries else ""

    # 自我记忆（最近的生活片段，不参与语义检索时直接取最近 5 条）
    recent_self = self_entries[-5:]
    self_text = "\n".join(e["text"] for e in recent_self) if recent_self else "（今天还没有特别的事）"
    facts = memory.get("user_facts", [])
    facts_text = "\n".join(f"- {f}" for f in facts[-20:]) if facts else "（你还不太了解将臣大人的事）"
    daily = memory.get("daily_memories", [])
    daily_text = "\n".join(d["text"] for d in daily[-10:]) if daily else "（还没有过去的日记）"

    # 热搜/话题内容（按需加载详情）
    social_items = get_social_items(2)
    social_text = ""
    if social_items:
        lines = []
        for item in social_items:
            # 按需爬取话题详情
            if not item.get("detail"):
                detail = fetch_topic_detail(item)
                item["detail"] = detail  # 缓存起来，下次不用再爬
            src = f"[{item['source']}]"
            line = f"- {src} {item['word']}"
            if item.get("detail"):
                line += f"（摘要：{item['detail'][:150]}）"
            lines.append(line)
        social_text = "\n".join(lines)
    else:
        social_text = "（今天还没刷热搜）"

    # 距上次互动的时长
    gap_minutes = (time.time() - engine.last_contact) / 60
    if gap_minutes < 2:
        gap_text = "刚刚还在聊"
    elif gap_minutes < 30:
        gap_text = f"约{int(gap_minutes)}分钟前"
    elif gap_minutes < 120:
        gap_text = f"约{int(gap_minutes / 60)}小时前"
    elif gap_minutes < 1440:
        gap_text = f"约{int(gap_minutes / 60)}小时前"
    else:
        gap_text = f"约{int(gap_minutes / 1440)}天前"

    goals = memory.get("inner_goals", [])
    goals_text = ""
    if goals:
        lines = []
        for g in goals:
            lines.append(f"- （{g.get('nature', '私心')}）{g['goal']}")
        goals_text = "\n".join(lines)
    else:
        goals_text = "（还没有特别在意的事）"

    return f"""{persona}
【关于将臣大人，你所知道的】:
{facts_text}
【心中在意的事】:
{goals_text}
【自己今天的生活】:
{self_text}
【最近的事】: {summaries_text}
【过往的日子】: {daily_text}
【刚才刷到的热搜和话题】:
{social_text}
【此刻】: {get_game_time()[0]} {tod} {time_str} · {engine.activity} · 距上次对话：{gap_text}
【状态】: 心情 {engine.mood}({engine.mood_counter}) · 压力 {engine.stress} · 精力 {engine.energy} · 寂寞感 {engine.loneliness}
【重要】将臣大人现在可以在聊天中使用表情符号了。你在回复中也要自然地使用 emoji 表情，直接打出 😊✨💦😅🥰 这类字符。不是讨论表情功能，而是直接把 emoji 打出来。
"""


messages = [{"role": "system", "content": build_system_prompt()}]


# ========== 路由 ==========

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')


@app.route('/api/chat', methods=['POST'])
def chat():
    global messages, memory

    data = request.json
    user_msg = data.get('message', '')

    if not user_msg.strip():
        return jsonify({"reply": "将臣大人，您什么都没说呢...", "stats": stats_dict()})

    # 刷新系统时间上下文（传入用户消息用于语义检索）
    messages[0] = {"role": "system", "content": build_system_prompt(user_query=user_msg)}

    messages.append({"role": "user", "content": user_msg})
    res = call_ai(messages, endpoint="chat")

    if not res:
        return jsonify({"reply": "（信号好像断了...）", "stats": stats_dict()})

    apply_emotional_inertia(res.get("new_stress", engine.stress), res.get("mood", engine.mood))
    engine.energy = clamp(res.get("new_energy", engine.energy))
    reply = res.get("message_to_user", "...")

    messages.append({"role": "assistant", "content": reply})

    # 互动后降低寂寞感
    engine.loneliness = max(5, engine.loneliness - 25)
    engine.last_contact = time.time()

    # 用户发消息说明前端活跃，清空待投递消息
    memory["pending_messages"] = []

    # 保存记忆
    save_memory(reply, res.get("memory_summary", ""))
    add_user_fact(res.get("user_fact", ""))
    handle_goal_update(res.get("goal_update", ""))

    return jsonify({
        "reply": reply,
        "stats": stats_dict(),
        "mood": engine.mood,
        "activity": engine.activity,
        "game_time": get_game_time()[3],
        "game_day": get_game_time()[0],
        "time_desc": time_of_day(get_game_time()[1])
    })


@app.route('/api/init', methods=['GET'])
def init():
    global messages

    # 同步引擎状态到记忆
    engine.stress = memory["stats"].get("stress", engine.stress)
    engine.energy = memory["stats"].get("energy", engine.energy)

    messages = [{"role": "system", "content": build_system_prompt()}]

    init_user_msg = (
        "（将臣大人刚刚打开聊天窗口。请根据你现在的心情和正在做的事，自然地问候他。）\n\n"
        "【角色沉浸要求】在你的思考过程（<think>标签内）中，请遵守以下规则：\n"
        "1. 请以角色第一人称进行内心独白，用括号包裹内心活动，例如\"（心想：……）\"\n"
        "2. 用第一人称描写角色的内心感受，例如\"我暗自\"\"我觉得\"等\n"
        "3. 思考内容应沉浸在角色中，通过内心独白体会情感，再决定如何回应将臣大人"
    )
    res = call_ai(messages + [{"role": "user", "content": init_user_msg}], endpoint="init")
    if not res:
        res = {"new_stress": 50, "new_energy": 50, "mood": "平静",
               "message_to_user": "将臣大人，您来了。"}

    apply_emotional_inertia(res.get("new_stress", engine.stress), res.get("mood", engine.mood))
    engine.energy = clamp(res.get("new_energy", engine.energy))
    reply = res.get("message_to_user", "")

    messages.append({"role": "assistant", "content": reply})
    engine.last_contact = time.time()

    game_day, game_hour, _, time_str = get_game_time()

    # 取出待投递的主动消息
    pending = memory.get("pending_messages", [])

    return jsonify({
        "reply": reply,
        "stats": stats_dict(),
        "mood": engine.mood,
        "activity": engine.activity,
        "game_time": time_str,
        "game_day": game_day,
        "time_desc": time_of_day(game_hour),
        "pending_messages": pending
    })


@app.route('/api/poll', methods=['GET'])
def poll():
    """前端轮询：生活引擎tick + 主动消息检查"""
    global messages, last_self_snapshot

    # 记忆压缩检查（每 30 次轮询触发一次，约 2.5 分钟）
    if random.random() < 0.03:
        compress_memories()

    # 定时生活快照（每 12 小时生成一条自我反思日记）
    now_ts = time.time()
    if now_ts - last_self_snapshot > 43200 and ai_lock.acquire(blocking=False):
        try:
            recent_self = memory.get("self_memories", [])[-15:]
            if recent_self:
                items = "\n".join(e["text"] for e in recent_self)
                snap_prompt = (
                    "将以下芳乃今天的生活片段合并为一条日记式总结，40-80字，从芳乃第一人称视角，语气自然。"
                    "只输出总结文本，不要加前缀标签：\n" + items
                )
                snap_msgs = [
                    {"role": "system", "content": "你是朝武芳乃，正在回顾今天的生活。用一句话总结今天，自然、有情绪。"},
                    {"role": "user", "content": snap_prompt}
                ]
                result = call_ai(snap_msgs, expect_json=False, enable_thinking=False, endpoint="snapshot")
                if result and isinstance(result, str) and result.strip():
                    memory["self_memories"].append({
                        "text": f"{get_game_time()[0]}：{result.strip()[:80]}",
                        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                    })
                    save_data({"stress": engine.stress, "energy": engine.energy}, memory["summaries"])
        except Exception:
            pass
        finally:
            last_self_snapshot = now_ts
            ai_lock.release()
        # 推进生活模拟
    event = engine.tick()

    game_day, game_hour, _, time_str = get_game_time()

    # 没有新事件
    if event is None:
        return jsonify({
            "has_message": False,
            "stats": stats_dict(),
            "mood": engine.mood,
            "activity": engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour)
        })

    event_desc, ai_prompt, urgency = event

    # 无论是否分享给用户，都记录到自我记忆（芳乃一个人的生活痕迹）
    self_entry_text = f"{game_day} {time_of_day(game_hour)}：{event_desc}"
    existing_texts = {e.get("text", "") for e in memory.get("self_memories", [])}
    if self_entry_text not in existing_texts:
        memory["self_memories"].append({
            "text": self_entry_text,
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        })

    # 害羞过滤器：芳乃不一定每次都想说
    if not engine.should_message(urgency):
        return jsonify({
            "has_message": False,
            "stats": stats_dict(),
            "mood": engine.mood,
            "activity": engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour)
        })

    # 并发锁：如果上一次 AI 调用还在进行中，跳过本次
    if not ai_lock.acquire(blocking=False):
        return jsonify({
            "has_message": False,
            "stats": stats_dict(),
            "mood": engine.mood,
            "activity": engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour)
        })

    try:
        # 芳乃决定主动发消息了
        engine.last_proactive = time.time()
        messages[0] = {"role": "system", "content": build_system_prompt()}

        active_prompt = (
            f"【重要】现在你想主动找将臣大人说话。\n"
            f"现在是 {game_day} {time_of_day(game_hour)} {time_str}。\n"
            f"原因：{event_desc}\n"
            f"{ai_prompt}\n"
            f"你现在正在{engine.activity}，心情{engine.mood}。\n"
            f"注意：你是主动发起聊天的人。请根据此刻的时段自然地开场（不要晚上说中午好之类）。直接输出JSON，message_to_user 是你主动说的话。\n"
            f"要求: 必须以JSON格式回复，包含全部7个字段。"
        )

        res = call_ai(messages + [{"role": "user", "content": active_prompt}], endpoint="poll")

        if not res:
            return jsonify({
                "has_message": False,
                "stats": stats_dict(),
                "mood": engine.mood,
                "activity": engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })

        apply_emotional_inertia(res.get("new_stress", engine.stress), res.get("mood", engine.mood))
        engine.energy = clamp(res.get("new_energy", engine.energy))
        reply = res.get("message_to_user", "")

        messages.append({"role": "assistant", "content": reply})
        engine.loneliness = max(5, engine.loneliness - 20)
        engine.last_contact = time.time()

        save_memory(reply, res.get("memory_summary", ""))
        add_user_fact(res.get("user_fact", ""))
        handle_goal_update(res.get("goal_update", ""))

        # 持久化待投递消息（防止前端丢失）
        msg_id = str(int(time.time() * 1000))
        memory["pending_messages"].append({
            "id": msg_id,
            "text": reply,
            "event_desc": event_desc,
            "game_day": game_day,
            "game_time": time_str
        })
        # 只保留最近 5 条未投递
        memory["pending_messages"] = memory["pending_messages"][-5:]
        save_data({"stress": engine.stress, "energy": engine.energy}, memory["summaries"])

        return jsonify({
            "has_message": True,
            "reply": reply,
            "event_desc": event_desc,
            "msg_id": msg_id,
            "stats": stats_dict(),
            "mood": engine.mood,
            "activity": engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour)
        })
    finally:
        ai_lock.release()


@app.route('/api/state', methods=['GET'])
def state():
    """获取芳乃当前完整状态（调试用）"""
    game_day, game_hour, _, time_str = get_game_time()
    return jsonify({
        "stats": stats_dict(),
        "mood": engine.mood,
        "loneliness": engine.loneliness,
        "activity": engine.activity,
        "game_time": time_str,
        "game_day": game_day,
        "time_desc": time_of_day(game_hour),
        "recent_events": engine.recent_events[-5:] if engine.recent_events else []
    })


@app.route('/api/ack', methods=['POST'])
def ack():
    """前端确认收到主动消息，从待投递队列中移除"""
    data = request.json
    msg_id = data.get('msg_id', '')
    if msg_id:
        memory["pending_messages"] = [
            m for m in memory.get("pending_messages", [])
            if m.get("id") != msg_id
        ]
        save_data({"stress": engine.stress, "energy": engine.energy}, memory["summaries"])
    return jsonify({"ok": True})


def apply_emotional_inertia(ai_stress, ai_mood):
    """情绪惯性：stress 平滑过渡 + mood 概率切换"""
    old_stress = engine.stress
    old_mood = engine.mood

    # 1. Stress 平滑（按目标 mood 区分升降速度）
    dyn = MOOD_DYNAMICS.get(ai_mood, {"rise": 0.5, "fall": 0.5})
    factor = dyn["rise"] if ai_stress > old_stress else dyn["fall"]
    engine.stress = clamp(int(old_stress * (1 - factor) + ai_stress * factor))

    # 2. Mood 概率切换
    if ai_mood != old_mood:
        stress_delta = abs(engine.stress - old_stress)
        p = engine.mood_counter * 0.25 + stress_delta / 40 + 0.2
        if random.random() < min(p, 1.0):
            engine.mood = ai_mood
            engine.mood_counter = 0
        else:
            engine.mood_counter += 1
    else:
        engine.mood_counter += 1


def stats_dict():
    return {"stress": round(engine.stress), "energy": round(engine.energy)}


def clamp(v, lo=5, hi=95):
    return max(lo, min(hi, int(v)))


if __name__ == '__main__':
    start_social_fetcher()
    print("Yoshino life-engine server -> http://localhost:5000")
    print("Mode: event + emotion driven (not schedule-broadcast)")
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
