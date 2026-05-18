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

# ========== Kimi 视觉 API（图片描述） ==========
VISION_API_KEY = "sk-mrc9my4gANg4NiObGVcs8gS2pjjmgoFK2ZF5OQo55lRpppKX"
VISION_BASE_URL = "https://api.moonshot.cn/v1"
VISION_MODEL = "moonshot-v1-8k-vision-preview"
vision_client = OpenAI(api_key=VISION_API_KEY, base_url=VISION_BASE_URL)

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

# ========== 天气引擎 ==========
WEATHER_TRANSITIONS = {
    "晴":  {"晴": 0.70, "阴": 0.20, "小雨": 0.08, "大雨": 0.02},
    "阴":  {"晴": 0.20, "阴": 0.55, "小雨": 0.20, "大雨": 0.05},
    "小雨": {"晴": 0.15, "阴": 0.25, "小雨": 0.50, "大雨": 0.10},
    "大雨": {"晴": 0.05, "阴": 0.15, "小雨": 0.30, "大雨": 0.50},
}

SEASON_RAIN_MOD = {"春": 1.2, "夏": 1.5, "秋": 1.0, "冬": 0.5}

WEATHER_ATMOSPHERE = {
    "晴":  {"humidity": 0.30, "brightness": 0.90, "quietness": 0.40, "outdoor_energy": 0.90, "comfort": 0.80},
    "阴":  {"humidity": 0.60, "brightness": 0.30, "quietness": 0.50, "outdoor_energy": 0.40, "comfort": 0.50},
    "小雨": {"humidity": 0.80, "brightness": 0.30, "quietness": 0.70, "outdoor_energy": 0.20, "comfort": 0.40},
    "大雨": {"humidity": 0.95, "brightness": 0.15, "quietness": 0.85, "outdoor_energy": 0.05, "comfort": 0.20},
}

SEASON_ATMOSPHERE = {
    "春": {"humidity": 0.0, "brightness": 0.0, "quietness": -0.1, "outdoor_energy": 0.1, "comfort": 0.1},
    "夏": {"humidity": 0.1, "brightness": 0.05, "quietness": -0.2, "outdoor_energy": 0.2, "comfort": -0.1},
    "秋": {"humidity": 0.0, "brightness": -0.05, "quietness": 0.1, "outdoor_energy": 0.0, "comfort": 0.1},
    "冬": {"humidity": -0.2, "brightness": -0.1, "quietness": 0.25, "outdoor_energy": -0.2, "comfort": -0.15},
}


class WeatherEngine:
    def __init__(self, saved_state=None):
        if saved_state and "weather" in saved_state:
            self.current = saved_state["weather"]
            self.changed_at = saved_state.get("weather_changed_at", time.time())
            self.history = saved_state.get("weather_history", [])
        else:
            self.current = "晴"
            self.changed_at = time.time()
            self.history = []
        self._recheck_interval = 21600  # 6小时最短间隔，真实天气锋面不会几小时就过境

    def tick(self, season):
        now = time.time()
        if now - self.changed_at >= self._recheck_interval and random.random() < 0.08:
            self._transition(season)
            self.changed_at = now
            today = datetime.now().strftime("%m月%d日")
            self.history.append({"date": today, "weather": self.current})
            if len(self.history) > 7:
                self.history = self.history[-7:]

    def _transition(self, season):
        base = WEATHER_TRANSITIONS.get(self.current, WEATHER_TRANSITIONS["晴"]).copy()
        mod = SEASON_RAIN_MOD.get(season, 1.0)
        for k in ["小雨", "大雨"]:
            base[k] *= mod
        total = sum(base.values())
        for k in base:
            base[k] /= total
        r = random.random()
        cumulative = 0
        for weather, prob in base.items():
            cumulative += prob
            if r <= cumulative:
                self.current = weather
                return

    def get_streak(self, weather):
        count = 0
        for entry in reversed(self.history):
            if entry["weather"] == weather:
                count += 1
            else:
                break
        return count

    def was_recently(self, weather, days=7):
        cutoff = len(self.history) - days
        for entry in self.history[cutoff:]:
            if entry["weather"] == weather:
                return True
        return False

    def to_dict(self):
        return {
            "weather": self.current,
            "weather_changed_at": self.changed_at,
            "weather_history": self.history[-7:],
        }


class CalendarContext:
    WEEKDAY_JP = ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日"]
    EXAM_DATES = {"06-20", "06-21", "06-22", "01-15", "01-16", "01-17"}
    FESTIVAL_DATES = {"08-15": "夏祭り", "01-01": "初詣", "05-05": "端午の節句"}

    def get_weekday_jp(self):
        return self.WEEKDAY_JP[datetime.now().weekday()]

    def get_season(self, month=None):
        if month is None:
            month = datetime.now().month
        if 3 <= month <= 5: return "春"
        if 6 <= month <= 8: return "夏"
        if 9 <= month <= 11: return "秋"
        return "冬"

    def get_school_period(self):
        today = datetime.now().strftime("%m-%d")
        if today in self.EXAM_DATES:
            return "考试周"
        month = datetime.now().month
        day = datetime.now().day
        if (month == 7 and day >= 21) or (month == 8) or (month == 9 and day <= 1):
            return "假期"
        if month == 12 and day >= 25:
            return "假期"
        return "通常"

    def get_today_festival(self):
        today = datetime.now().strftime("%m-%d")
        return self.FESTIVAL_DATES.get(today)

    def is_weekend(self):
        return datetime.now().weekday() >= 5


class WorldState:
    def __init__(self, saved_state=None):
        if saved_state and "atmosphere" in saved_state:
            self.dimensions = dict(saved_state["atmosphere"])
        else:
            self.dimensions = {"humidity": 0.5, "brightness": 0.5, "quietness": 0.5,
                               "outdoor_energy": 0.5, "comfort": 0.7}
        self._targets = dict(self.dimensions)
        self._drift_rate = 0.002

    def set_targets_from_context(self, weather, season, game_hour):
        target = dict(WEATHER_ATMOSPHERE.get(weather, WEATHER_ATMOSPHERE["晴"]))
        sa = SEASON_ATMOSPHERE.get(season, {})
        for dim in target:
            target[dim] = max(0.05, min(0.95, target[dim] + sa.get(dim, 0.0)))
        if 22 <= game_hour or game_hour < 5:
            target["brightness"] = 0.10
            target["quietness"] = 0.90
            target["outdoor_energy"] = 0.05
        elif 19 <= game_hour < 22:
            target["brightness"] = max(0.10, target["brightness"] - 0.40)
            target["quietness"] = min(0.90, target["quietness"] + 0.20)
        elif 17 <= game_hour < 19:
            target["brightness"] = max(0.15, target["brightness"] - 0.20)
            target["quietness"] = min(0.85, target["quietness"] + 0.10)
        elif 5 <= game_hour < 7:
            target["brightness"] = max(0.20, target["brightness"] - 0.30)
            target["quietness"] = min(0.85, target["quietness"] + 0.30)
        self._targets = target

    def tick(self):
        for dim in self.dimensions:
            diff = self._targets[dim] - self.dimensions[dim]
            step = diff * self._drift_rate + random.uniform(-0.008, 0.008)
            self.dimensions[dim] = max(0.05, min(0.95, self.dimensions[dim] + step))

    def to_natural_language(self):
        h = self.dimensions["humidity"]
        b = self.dimensions["brightness"]
        q = self.dimensions["quietness"]
        o = self.dimensions["outdoor_energy"]
        c = self.dimensions["comfort"]
        phrases = []
        if h > 0.75: phrases.append("空气黏糊糊的")
        elif h > 0.55: phrases.append("空气潮潮的")
        if b > 0.80: phrases.append("阳光很好")
        elif b < 0.20: phrases.append("天色暗沉")
        elif b < 0.40: phrases.append("灰蒙蒙的")
        if q > 0.75: phrases.append("只听得见雨声")
        elif q > 0.55: phrases.append("很安静")
        if o > 0.70: phrases.append("外面很热闹")
        elif o < 0.20: phrases.append("路上没人")
        if c < 0.30: phrases.append("整个人有点烦躁")
        elif c > 0.75: phrases.append("让人安心的氛围")
        return " · ".join(phrases) if phrases else ""

    def to_dict(self):
        return {"atmosphere": {k: round(v, 3) for k, v in self.dimensions.items()}}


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
        self.pending_event = None
        # World Mood Layer
        self.world = WorldState()
        self.weather_engine = WeatherEngine()
        self.calendar = CalendarContext()
        self.stress_baseline = 25
        self.energy_modifier = 1.0
        self._last_hard_event = ""
        self._last_hard_event_time = 0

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
        _, game_hour, _, _ = get_game_time()

        # 0. 更新当前活动
        self._update_activity(game_hour)

        # === 世界情绪层：天气 → 氛围 → 潜在影响 ===
        season = self.calendar.get_season()
        self.weather_engine.tick(season)
        self.world.set_targets_from_context(self.weather_engine.current, season, game_hour)
        self.world.tick()

        h = self.world.dimensions["humidity"]
        b = self.world.dimensions["brightness"]
        q = self.world.dimensions["quietness"]
        c = self.world.dimensions["comfort"]

        self.stress_baseline = 15 + int((1 - c) * 15 + h * 10)
        self.energy_modifier = min(1.25, 1.0 + h * 0.30)
        self.introspection_bias = min(0.7, q * 0.4 + (1 - b) * 0.3)
        self.proactive_urge = min(0.4, q * 0.2 + (1 - c) * 0.2)
        # === 世界情绪层结束 ===

        # 1. 自然状态变化
        if 6 <= game_hour < 22:
            self.energy = max(10, self.energy - random.uniform(0, 0.02) * self.energy_modifier)
        else:
            recovery = random.uniform(0.02, 0.05) * (2.0 - self.energy_modifier)
            self.energy = min(100, self.energy + recovery)

        idle_hours = (now - self.last_contact) / 3600
        self.loneliness = min(95, 15 + idle_hours * 12)

        # 2. 硬事件优先（从世界状态检测，不随机生成）
        hard_event = self._detect_hard_event()
        if hard_event:
            self.last_event_time = now
            self.recent_events.append(hard_event)
            if len(self.recent_events) > 20:
                self.recent_events = self.recent_events[-20:]
            return hard_event

        # 3. 随机事件生成（每 30-120 分钟）
        elapsed = now - self.last_event_time
        if elapsed > random.uniform(1800, 7200):
            self.last_event_time = now
            event = self._generate_event(game_hour)
            if event:
                self.recent_events.append(event)
                if len(self.recent_events) > 20:
                    self.recent_events = self.recent_events[-20:]
                return event

        # 4. 高寂寞触发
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

    def _detect_hard_event(self):
        """检测硬事件（从世界状态推导，不随机生成）。返回 (event_desc, ai_prompt, urgency) 或 None"""
        now = time.time()
        if now - self._last_hard_event_time < 14400:
            return None

        weather = self.weather_engine.current
        season = self.calendar.get_season()
        school = self.calendar.get_school_period()
        event = None

        # 祭典当日
        today_festival = self.calendar.get_today_festival()
        if today_festival:
            event = (
                f"今天是{today_festival}，神社里很热闹",
                f"今天神社的{today_festival}活动开始了，参拜的人比平时多了不少。虽然有点忙但心情很好，想和将臣大人说说今天的热闹。",
                65
            )

        # 久雨初晴（≥3天连续雨天后首次放晴）
        if weather == "晴":
            rain_streak = 0
            for entry in reversed(self.weather_engine.history[:-1] if len(self.weather_engine.history) > 1 else self.weather_engine.history):
                if entry["weather"] in ("小雨", "大雨"):
                    rain_streak += 1
                else:
                    break
            if rain_streak >= 3:
                event = (
                    "久违的晴天，空气里还有雨水的味道",
                    "下了好几天的雨终于停了，阳光从云缝里漏下来。整个人都觉得轻快了不少，想和将臣大人分享这份晴朗。",
                    55
                )

        # 考试周
        if school == "考试周" and self._last_hard_event != "exam_period":
            today_md = datetime.now().strftime("%m-%d")
            if today_md in CalendarContext.EXAM_DATES:
                event = (
                    "考试周到了，有点紧张",
                    "考试周开始了，你有些紧张。昨晚复习到挺晚的，但总觉得还没完全准备好。想和将臣大人说说话缓解一下压力。",
                    70
                )

        # 初雪（冬季首次大雨 = 雪）
        if weather == "大雨" and season == "冬":
            recent_heavy = self.weather_engine.was_recently("大雨", days=7)
            if not recent_heavy:
                event = (
                    "今天下了大雪，神社的屋顶都白了",
                    "今年第一场雪来了，神社的屋顶覆上了一层白色。空气很安静很冷，你想叫将臣大人也看看。",
                    60
                )

        # 新学期
        month = datetime.now().month
        day = datetime.now().day
        if (month == 4 and day == 1) or (month == 9 and day == 1):
            if self._last_hard_event != "new_semester":
                event = (
                    "新学期开始了",
                    "新学期开始了，换了新的教室和课程表。心里有些期待也有些不安，想和将臣大人说说新学期的事。",
                    55
                )

        if event:
            self._last_hard_event = event[0]
            self._last_hard_event_time = now
        return event

    def should_message(self, event_urgency):
        """判定芳乃是否决定发消息（害羞过滤器）"""
        now = time.time()
        idle_hours = (now - self.last_contact) / 3600

        # 计算冲动值（世界氛围的 proactive_urge 轻微推高冲动）
        urge = (
            event_urgency * 0.45 +
            self.loneliness * 0.30 +
            (100 - self.energy) * 0.10 +
            idle_hours * 0.15 +
            self.proactive_urge * 15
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
        cleaned = []
        for s in memory["summaries"][-100:]:
            if isinstance(s, str):
                cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
            else:
                cleaned.append(s)
        data = {
            "stats": memory.get("stats", {"stress": 50, "energy": 60}),
            "summaries": cleaned,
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

    # 加载世界状态（向后兼容：旧 memory 无此字段自动初始化）
    world_data = memory.get("world_state", None)
    if world_data:
        engine.world = WorldState(world_data)
        engine.weather_engine = WeatherEngine(world_data)
    # 无需 else —— engine.__init__ 已用默认值初始化

    # 恢复计时器，避免重启丢失进度
    global last_self_snapshot
    saved_snapshot = memory.get("last_self_snapshot")
    if saved_snapshot:
        last_self_snapshot = saved_snapshot
    saved_event_time = memory.get("last_event_time")
    if saved_event_time:
        engine.last_event_time = saved_event_time

    return persona, memory


def save_data(stats, summaries):
    # 防御：强制所有 summary 为对象格式，防止字符串混入导致格式回退
    cleaned = []
    for s in summaries[-100:]:
        if isinstance(s, str):
            cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
        else:
            cleaned.append(s)
    data = {
        "stats": stats,
        "summaries": cleaned,
        "daily_memories": memory.get("daily_memories", [])[-30:],
        "user_facts": memory.get("user_facts", [])[-20:],
        "inner_goals": memory.get("inner_goals", [])[-5:],
        "pending_messages": memory.get("pending_messages", []),
        "self_memories": memory.get("self_memories", [])[-300:],
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "world_state": {
            **engine.weather_engine.to_dict(),
            **engine.world.to_dict(),
        },
        "last_self_snapshot": last_self_snapshot,
        "last_event_time": engine.last_event_time,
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
            save_data({"stress": engine.stress, "energy": engine.energy}, memory["summaries"])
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


AI_LOG_FILE = "ai_log.csv"
AI_LOG_MAX = 200

def _log_chat(ts, user_msg, image_desc, ai_reply):
    """追加一条对话记录到 CSV 日志（用户+AI 合为一行）"""
    import csv as _csv
    try:
        file_exists = os.path.exists(AI_LOG_FILE)
        rows = []
        if file_exists:
            with open(AI_LOG_FILE, 'r', encoding='utf-8-sig', newline='') as f:
                reader = _csv.reader(f)
                header = next(reader, None)
                rows = list(reader)
        else:
            header = ["ts", "user_message", "image_description", "ai_reply"]

        # 转义换行符，保证每行是独立 CSV 行
        def escape(s):
            return s.replace('\n', '\\n').replace('\r', '\\r') if s else ""

        rows.append([ts, escape(user_msg), escape(image_desc), escape(ai_reply)])
        rows = rows[-AI_LOG_MAX:]

        with open(AI_LOG_FILE, 'w', encoding='utf-8-sig', newline='') as f:
            writer = _csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
    except Exception:
        pass


def _log_event(endpoint, data):
    """追加非对话事件到 CSV 日志（compress/snapshot/poll）；chat 由 /api/chat 自己记"""
    if endpoint == "chat":
        return
    _log_chat(datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
              f"[{endpoint}]", "",
              data.get("text", data.get("message_to_user", str(data)[:200])))


def describe_image(base64_data):
    """调 Kimi 视觉模型，返回图片的中文描述。失败返回空字符串。"""
    if not base64_data or not base64_data.strip():
        return ""
    # 去掉可能的 data:image/...;base64, 前缀
    b64 = base64_data.strip()
    if "," in b64 and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        resp = vision_client.chat.completions.create(
            model=VISION_MODEL,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    {"type": "text", "text": "请用中文描述这张照片的内容。包括场景、人物（如果有）、氛围、光线、值得注意的细节。80-150字，自然口语化，不要评价照片质量。"}
                ]
            }],
            max_tokens=256,
            temperature=0.5,
        )
        text = resp.choices[0].message.content
        return text.strip() if text else ""
    except Exception as e:
        print(f"[Vision API error] {e}")
        return ""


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
                    _log_event(endpoint, res)
                    return res
            else:
                _log_event(endpoint, {"text": content})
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


def _atmosphere_text(eng):
    """生成氛围描述——只输出中文短句，不输出数字"""
    parts = []
    w = eng.weather_engine.current
    atm = eng.world
    # 天气
    parts.append({"晴": "天气晴朗", "阴": "天气阴沉", "小雨": "下着小雨", "大雨": "下着大雨"}.get(w, w))
    # 曜日 + 季节
    parts.append(eng.calendar.get_weekday_jp())
    parts.append(eng.calendar.get_season())
    # 学校阶段（非常规时显示）
    school = eng.calendar.get_school_period()
    if school != "通常":
        parts.append(school)
    # 祭典
    festival = eng.calendar.get_today_festival()
    if festival:
        parts.append(f"今日是{festival}")
    # 氛围片段（不包含数字）
    atmos = atm.to_natural_language()
    if atmos:
        parts.append(atmos)
    # 连续阴雨提示
    if w in ("小雨", "大雨"):
        streak = eng.weather_engine.get_streak(w)
        if streak >= 3:
            parts.append(f"已经连续下了{streak}天雨")
    return " · ".join(parts)


def build_system_prompt(user_query=None, image_description=None):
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

    image_section = ""
    if image_description:
        image_section = f"""【此刻的画面】
将臣大人刚才发来了一张照片。画面描述：{image_description}
你身处另一个世界，但能通过这张照片看到他的世界一隅。请根据你对画面的感受自然地回应他。
不要解释你如何看到的，就像收到恋人发来的照片那样，自然地聊画面里的内容就好。

"""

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
{image_section}【此刻】: {get_game_time()[0]} {tod} {time_str} · {_atmosphere_text(engine)} · {engine.activity} · 距上次对话：{gap_text}
【状态】: 心情 {engine.mood}({engine.mood_counter}) · 压力 {engine.stress} · 精力 {engine.energy} · 寂寞感 {engine.loneliness}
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

    # 图片描述（Kimi 视觉皮层）
    image_b64 = data.get('image', '')
    image_desc = describe_image(image_b64) if image_b64 else ""
    if not user_msg.strip() and not image_desc:
        return jsonify({"reply": "将臣大人，您什么都没说呢...", "stats": stats_dict()})

    # 如果只发图没说话，给一个默认消息
    display_msg = user_msg.strip() if user_msg.strip() else "（发来了一张照片）"

    # 刷新系统时间上下文（传入用户消息用于语义检索，含图片描述）
    messages[0] = {"role": "system", "content": build_system_prompt(user_query=user_msg, image_description=image_desc)}

    user_content = display_msg
    if image_desc:
        user_content += f"\n[系统提示：将臣大人刚才发了一张照片。照片的视觉描述如下：{image_desc}]"
    messages.append({"role": "user", "content": user_content})
    res = call_ai(messages, endpoint="chat")

    if not res:
        return jsonify({"reply": "（信号好像断了...）", "stats": stats_dict()})

    apply_emotional_inertia(res.get("new_stress", engine.stress), res.get("mood", engine.mood))
    engine.energy = clamp(res.get("new_energy", engine.energy))
    reply = res.get("message_to_user", "...")
    _log_chat(datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), user_msg, image_desc, reply)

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

    game_day, game_hour, _, time_str = get_game_time()
    pending = memory.get("pending_messages", [])

    return jsonify({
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

    # 定时生活快照（每 8 小时生成一条自我反思日记，一天三次）
    now_ts = time.time()
    if now_ts - last_self_snapshot > 28800 and ai_lock.acquire(blocking=False):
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
        "recent_events": engine.recent_events[-5:] if engine.recent_events else [],
        "world": {
            "weather": engine.weather_engine.current,
            "atmosphere": {k: round(v, 3) for k, v in engine.world.dimensions.items()},
            "season": engine.calendar.get_season(),
            "weekday": engine.calendar.get_weekday_jp(),
            "stress_baseline": engine.stress_baseline,
            "energy_modifier": round(engine.energy_modifier, 3),
        }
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

    # 1. Stress 平滑（按目标 mood 区分升降速度），世界氛围影响下限
    dyn = MOOD_DYNAMICS.get(ai_mood, {"rise": 0.5, "fall": 0.5})
    factor = dyn["rise"] if ai_stress > old_stress else dyn["fall"]
    smoothed = int(old_stress * (1 - factor) + ai_stress * factor)
    engine.stress = clamp(max(smoothed, engine.stress_baseline))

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
