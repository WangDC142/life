import random
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime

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

@dataclass
class TaskTemplate:
    id: str
    title: str
    start: str
    end: str
    category: str
    interruptible: bool = True
    private_thoughts: list = field(default_factory=list)
    event_pool: list = field(default_factory=list)
    status: str = "planned"
    completion: float = 0.0
    changed_by: str = ""
    change_reason: str = ""


@dataclass
class DailyArc:
    theme: str
    tone: str
    main_goal: str


@dataclass
class CurrentTask:
    id: str
    title: str
    start: str
    end: str
    progress: float
    interruptible: bool
    private_thought: str = ""
    category: str = "daily"
    last_interrupted_at: str = ""
    status: str = "planned"
    completion: float = 0.0
    changed_by: str = ""
    change_reason: str = ""


@dataclass
class DailyPlan:
    date: str
    arc: DailyArc
    tasks: list
    generated_at: str


def _minutes(value):
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def _now_minutes():
    now = datetime.now()
    return now.hour * 60 + now.minute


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
        self.world = WorldState()
        self.weather_engine = WeatherEngine()
        self.calendar = CalendarContext()
        self.stress_baseline = 25
        self.energy_modifier = 1.0
        self.introspection_bias = 0.0
        self.proactive_urge = 0.0
        self._last_hard_event = ""
        self._last_hard_event_time = 0
        self.daily_plan = None
        self.current_task = None
        self.life_state_date = ""
        self.triggered_task_events = {}
        self.last_interruption = None
        self.interruption_state = {}
        self.plan_changes = []
        self.ensure_daily_plan()

    def load_life_state(self, state):
        if not isinstance(state, dict):
            self.ensure_daily_plan(force=True)
            return
        plan = state.get("daily_plan")
        if isinstance(plan, dict) and plan.get("date") == get_game_time()[0] and state.get("schema_version") == 2:
            arc_data = plan.get("arc", {})
            self.daily_plan = DailyPlan(
                date=plan.get("date", get_game_time()[0]),
                arc=DailyArc(
                    theme=arc_data.get("theme", "安静的一天"),
                    tone=arc_data.get("tone", "平稳"),
                    main_goal=arc_data.get("main_goal", "把今天认真过完"),
                ),
                tasks=plan.get("tasks", []),
                generated_at=plan.get("generated_at", datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
            )
            self.life_state_date = self.daily_plan.date
            self.triggered_task_events = state.get("triggered_task_events", {}) or {}
            self.last_interruption = state.get("last_interruption")
            self.interruption_state = state.get("interruption_state", {}) or {}
            self.plan_changes = state.get("plan_changes", []) or []
        else:
            self.ensure_daily_plan(force=True)
        self._select_current_task()

    def ensure_daily_plan(self, force=False):
        today = get_game_time()[0]
        if not force and self.daily_plan and self.daily_plan.date == today:
            return
        self.daily_plan = self._generate_daily_plan(today)
        self.life_state_date = today
        self.triggered_task_events = {}
        self.plan_changes = []
        self.interruption_state = {}
        self.current_task = None
        self._select_current_task()

    def _generate_daily_plan(self, today):
        season = self.calendar.get_season()
        school = self.calendar.get_school_period()
        festival = self.calendar.get_today_festival()
        is_weekend = self.calendar.is_weekend() or school == "假期"

        if festival:
            arc = DailyArc(f"{festival}的神社忙碌日", "认真、热闹，夹着一点想分享给将臣大人的雀跃", "帮神社把祭典事务稳稳处理完")
        elif school == "考试周":
            arc = DailyArc("考试周的紧张复习日", "努力镇定，但心里有些发紧", "完成学校考试和晚上的复习")
        elif self.weather_engine.current in ("小雨", "大雨"):
            arc = DailyArc("雨声里的安静日常", "内省、柔软，稍微有点想念", "在雨天也把神社和学习照顾好")
        elif is_weekend:
            arc = DailyArc("神社事务和自我练习的一天", "踏实、专注，偶尔放松", "整理神社、练习神乐舞，也给自己一点休息")
        else:
            arc = DailyArc("上学与神社之间的普通一天", "平稳、认真，带着一点期待", "上课、回神社帮忙，并继续练习神乐舞")

        tasks = self._build_task_templates(is_weekend=is_weekend, school=school, festival=festival, season=season)
        return DailyPlan(today, arc, [asdict(task) for task in tasks], datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))

    def _build_task_templates(self, is_weekend=False, school="通常", festival=None, season="春"):
        morning_chore = "祭典准备和境内整理" if festival else "清扫神社落叶"
        evening_focus = "祭典前的神乐舞练习" if festival else "练习神乐舞"
        study_title = "考试复习" if school == "考试周" else "写作业和整理笔记"
        weather_thought = "雨声让神社显得很安静。" if self.weather_engine.current in ("小雨", "大雨") else "今天的空气还算清爽。"

        if is_weekend:
            return [
                self._task("sleep", "就寝中", "00:00", "06:20", "rest", False, ["还在被窝里，意识很浅。"]),
                self._task("morning_clean", morning_chore, "06:20", "08:00", "shrine", True, [weather_thought, "想把参道扫得干干净净。"]),
                self._task("breakfast", "吃早饭", "08:00", "08:40", "home", True, ["茉子做的早饭让人安心。"]),
                self._task("shrine_duty", "处理神社事务", "08:40", "11:40", "shrine", True, ["香油钱箱和护身符都要仔细确认。"]),
                self._task("lunch", "吃午饭", "11:40", "12:40", "home", True, ["午饭时会稍微放松下来。"]),
                self._task("practice", evening_focus, "12:40", "15:00", "practice", True, ["今天想把转身动作练稳一点。"]),
                self._task("free_reading", "看小说和休息", "15:00", "17:00", "private", True, ["难得有一点自己的时间。"]),
                self._task("evening_shrine", "傍晚巡看神社", "17:00", "18:30", "shrine", True, ["夕阳落在屋檐上时会想起将臣大人。"]),
                self._task("dinner", "吃晚饭", "18:30", "19:30", "home", True, ["晚饭后身体终于松下来一点。"]),
                self._task("night_private", "洗澡后看恋爱小说", "19:30", "22:20", "private", True, ["夜里安静下来，心事会变得更明显。"]),
                self._task("sleep", "就寝中", "22:20", "24:00", "rest", False, ["已经准备睡了，只能迷迷糊糊地回一点。"]),
            ]

        return [
            self._task("sleep", "就寝中", "00:00", "05:50", "rest", False, ["还在睡梦里。"]),
            self._task("wake", "起床洗漱", "05:50", "06:20", "home", True, ["还没完全清醒，但得开始一天了。"]),
            self._task("morning_clean", morning_chore, "06:20", "07:10", "shrine", True, [weather_thought, "上学前要先把神社照看好。"]),
            self._task("breakfast_school", "吃早饭并准备上学", "07:10", "08:00", "home", True, ["换好校服，书包也要检查。"]),
            self._task("school_morning", "在学校上课", "08:00", "12:00", "school", False, ["课上不能一直看手机，只能在课间偷偷确认。"]),
            self._task("lunch_school", "和同学吃午饭", "12:00", "13:00", "school", True, ["午休时会稍微想起将臣大人。"]),
            self._task("school_afternoon", "下午课程和社团", "13:00", "15:40", "school", False, ["下午容易犯困，但还是要认真听。"]),
            self._task("return_shrine", "放学回神社", "15:40", "16:30", "commute", True, ["回去的路上会看见商店街和夕光。"]),
            self._task("shrine_duty", "处理神社事务", "16:30", "17:30", "shrine", True, ["护身符和香油钱箱都要确认。"]),
            self._task("practice", evening_focus, "17:30", "18:50", "practice", True, ["今天想把神乐舞练得更稳。"]),
            self._task("dinner", "吃晚饭", "18:50", "19:40", "home", True, ["晚饭时终于能坐下来喘口气。"]),
            self._task("study", study_title, "19:40", "21:00", "study", True, ["想把作业快点写完，也不想让将臣大人担心。"]),
            self._task("night_private", "洗澡后看恋爱小说", "21:00", "22:30", "private", True, ["夜里安静下来，心事会变得更明显。"]),
            self._task("sleep", "就寝中", "22:30", "24:00", "rest", False, ["已经准备睡了，只能迷迷糊糊地回一点。"]),
        ]

    def _task(self, task_id, title, start, end, category, interruptible=True, private_thoughts=None):
        return TaskTemplate(
            task_id,
            title,
            start,
            end,
            category,
            interruptible,
            private_thoughts or [],
            self._event_pool_for(task_id, title, category),
        )

    def _event_pool_for(self, task_id, title, category):
        pools = {
            "morning_clean": [
                ("清扫时发现落叶比平时多，手臂有点酸", "你正在清扫神社，落叶比预想多，手臂有点酸。想和将臣大人小小抱怨一下，但又不想让他担心。", 42, 0.45),
                ("晨光照在神社屋顶上很好看", "清晨的光落在神社屋顶上，你忽然想如果能让将臣大人也看见就好了。", 55, 0.25),
            ],
            "school_morning": [
                ("课间听到同学讨论没听过的话题", "课间同学们聊起你不太懂的话题，你有点插不上话，想和将臣大人说说这种小小的孤单。", 45, 0.50),
                ("老师表扬了你的作业", "老师表扬了你的作业，你第一个想告诉的人是将臣大人。", 50, 0.85),
            ],
            "lunch_school": [("午休时偷偷想了一下将臣大人", "午休安静下来，你突然有点想将臣大人，想悄悄发一条消息。", 60, 0.55)],
            "return_shrine": [("放学路上看到一家新开的店", "放学路上看到一家新开的店，你觉得将臣大人可能会喜欢，想告诉他。", 48, 0.45)],
            "shrine_duty": [
                ("香油钱箱比平时重了一点", "今天神社香火不错，你有一点小小的成就感，想和将臣大人分享。", 42, 0.50),
                ("清点护身符时发现少了一个", "清点护身符时发现少了一个，找了好一会儿，有点懊恼，想听将臣大人安慰两句。", 52, 0.65),
            ],
            "practice": [
                ("神乐舞的转身动作练稳了一点", "练习神乐舞时，你感觉转身动作比昨天稳了一点，想把这个小进步告诉将臣大人。", 55, 0.55),
                ("练舞时不小心踩到袖子", "练习神乐舞时出了个小糗事，又好气又好笑，想和将臣大人分享。", 52, 0.75),
                ("练习到一半想起将臣大人说想看神乐舞", "练习时想起将臣大人说过想看你跳神乐舞，忽然更想认真练好。", 62, 0.35),
            ],
            "study": [
                ("作业卡住了一小会儿", "写作业时卡住了一小会儿，有点挫败，但又想自己先努力一下。", 45, 0.50),
                ("复习时想起要监督将臣大人早睡", "整理笔记时想到将臣大人也需要早点休息，你想提醒他不要太勉强。", 48, 0.80),
            ],
            "night_private": [
                ("看恋爱小说时被一段情节打动", "读到一段特别动人的情节，让你想到了自己和将臣大人，想和他说说心里话。", 58, 0.45),
                ("洗完澡后安静下来，忽然有点想撒娇", "洗完澡后周围安静下来，你有点想将臣大人，也有一点不好意思主动。", 65, 0.70),
            ],
            "free_reading": [("看小说时被一段情节打动", "休息时读到一段温柔的情节，你忽然想和将臣大人聊聊。", 50, 0.55)],
        }
        return pools.get(task_id, [(f"{title}时想起将臣大人", f"你正在{title}，忽然想起将臣大人，想自然地和他说句话。", 45, 0.50)])

    def _select_current_task(self):
        self.ensure_daily_plan()
        now_min = _now_minutes()
        selected = None
        fallback = None
        for raw in self.daily_plan.tasks:
            start = _minutes(raw["start"])
            end = _minutes(raw["end"])
            if end <= start:
                end = 24 * 60
            if raw.get("status") == "skipped":
                if start <= now_min < end:
                    fallback = raw
                continue
            if start <= now_min < end:
                selected = raw
                break
        if selected is None:
            selected = self._replacement_for_skipped(fallback, now_min) if fallback else self.daily_plan.tasks[-1]

        start = _minutes(selected["start"])
        end = _minutes(selected["end"])
        if end <= start:
            end = 24 * 60
        progress = 1.0 if end == start else (now_min - start) / (end - start)
        progress = max(0.0, min(1.0, progress))
        selected["completion"] = round(progress, 3)
        if selected.get("status") not in ("skipped", "compressed", "delayed", "replaced"):
            selected["status"] = "active"
        thoughts = selected.get("private_thoughts", [])
        thought = random.choice(thoughts) if thoughts else ""
        previous_interrupt = ""
        if self.current_task and self.current_task.id == selected["id"]:
            previous_interrupt = self.current_task.last_interrupted_at
            thought = self.current_task.private_thought or thought
        self.current_task = CurrentTask(
            selected["id"],
            selected["title"],
            selected["start"],
            selected["end"],
            round(progress, 3),
            selected.get("interruptible", True),
            thought,
            selected.get("category", "daily"),
            previous_interrupt,
            selected.get("status", "planned"),
            selected.get("completion", round(progress, 3)),
            selected.get("changed_by", ""),
            selected.get("change_reason", ""),
        )
        self.activity = self.current_task.title

    def _replacement_for_skipped(self, skipped_task, now_min):
        title = skipped_task.get("replacement_title") or "休息一下"
        return {
            "id": f"replacement_{skipped_task.get('id', 'task')}",
            "title": title,
            "start": skipped_task.get("start", "00:00"),
            "end": skipped_task.get("end", "24:00"),
            "category": "rest",
            "interruptible": True,
            "private_thoughts": [skipped_task.get("change_reason") or "因为答应过将臣大人，所以今天先这样安排。"],
            "event_pool": [],
            "status": "active",
            "completion": 0.0,
            "changed_by": skipped_task.get("changed_by", "user_request"),
            "change_reason": skipped_task.get("change_reason", ""),
        }

    def note_user_interruption(self, request_text=""):
        self._select_current_task()
        if not self.current_task:
            return
        now = datetime.now()
        ts = now.strftime("%Y-%m-%dT%H:%M:%S")
        self.current_task.last_interrupted_at = ts
        self.last_interruption = {"task_id": self.current_task.id, "task_title": self.current_task.title, "interruptible": self.current_task.interruptible, "ts": ts}
        state = self.interruption_state
        previous_task = state.get("task_id")
        last_ts = state.get("last_message_at")
        continued = False
        if previous_task == self.current_task.id and last_ts:
            try:
                continued = (now - datetime.strptime(last_ts, "%Y-%m-%dT%H:%M:%S")).total_seconds() <= 15 * 60
            except ValueError:
                continued = False
        if not continued:
            state = {
                "task_id": self.current_task.id,
                "task_title": self.current_task.title,
                "started_at": ts,
                "last_message_at": ts,
                "message_count": 1,
                "interrupted_minutes": 0,
                "impact": "light",
                "note": "",
                "last_request_text": request_text,
            }
        else:
            try:
                started = datetime.strptime(state.get("started_at", ts), "%Y-%m-%dT%H:%M:%S")
                interrupted_minutes = int((now - started).total_seconds() / 60)
            except ValueError:
                interrupted_minutes = 0
            state["last_message_at"] = ts
            state["message_count"] = int(state.get("message_count", 0)) + 1
            state["interrupted_minutes"] = interrupted_minutes
            state["last_request_text"] = request_text
            self._apply_interruption_impact(state)
        self.interruption_state = state

    def _apply_interruption_impact(self, state):
        if not self.current_task:
            return
        minutes = int(state.get("interrupted_minutes", 0))
        category = self.current_task.category
        if minutes < 10:
            return
        if category in ("school", "rest"):
            state["impact"] = "distracted"
            state["note"] = "聊天影响到了不可轻易调整的任务，只作为分心记录。"
            return
        if category in ("practice", "study", "shrine") and minutes >= 25:
            state["impact"] = "compressed"
            state["note"] = f"和将臣大人聊得久了一点，{self.current_task.title}被压缩。"
            self._mark_task_changed(self.current_task.id, "compressed", 0.65, "chat_duration", state["note"])
            self._add_plan_change("chat_duration", "shorten_task", self.current_task.id, True, state["note"], state.get("last_request_text", ""), "虽然有点没做完，但并不后悔。")
        elif category in ("practice", "study", "shrine"):
            state["impact"] = "delayed"
            state["note"] = f"{self.current_task.title}被聊天打断了一会儿。"
        else:
            state["impact"] = "light"
            state["note"] = "这是可以自然停下来的时间，没有明显打乱计划。"

    def apply_plan_update(self, plan_update, request_text="", reply_text=""):
        if not isinstance(plan_update, dict):
            return None
        update_type = (plan_update.get("type") or "none").strip()
        if update_type in ("", "none"):
            return None
        accepted = bool(plan_update.get("accepted"))
        target_id = plan_update.get("target_task_id") or plan_update.get("target") or ""
        if target_id in ("", "current", "当前任务"):
            self._select_current_task()
            target_id = self.current_task.id if self.current_task else ""
        reason = plan_update.get("reason") or "和将臣大人聊天后调整计划"
        emotional_note = plan_update.get("emotional_note") or ""
        replacement = plan_update.get("replacement_title") or plan_update.get("replacement") or ""

        target_id, update_type, replacement, reason = self._normalize_plan_update(
            target_id, update_type, replacement, reason, request_text, reply_text
        )

        if update_type == "note_preference":
            return self._add_plan_change("user_request", update_type, target_id, True, reason, request_text, emotional_note, reply_text)
        if not accepted:
            return self._add_plan_change("user_request", update_type, target_id, False, reason, request_text, emotional_note, reply_text)

        task = self._find_task(target_id)
        if not task:
            return self._add_plan_change("user_request", update_type, target_id, False, "没有找到可调整的任务", request_text, emotional_note, reply_text)
        if not self._can_change_task(task, update_type):
            return self._add_plan_change("user_request", update_type, target_id, False, f"{task.get('title')}属于不能随便取消或替换的任务", request_text, emotional_note, reply_text)

        if update_type == "skip_task":
            task["status"] = "skipped"
            task["completion"] = task.get("completion", 0.0)
            task["changed_by"] = "user_request"
            task["change_reason"] = reason
            if replacement:
                task["replacement_title"] = replacement
            effect = f"跳过{task.get('title')}"
            if replacement:
                effect += f"，改为{replacement}"
        elif update_type == "replace_task":
            original = task.get("title")
            task["title"] = replacement or "休息一下"
            task["category"] = "rest" if "休息" in task["title"] or "睡" in task["title"] else task.get("category", "private")
            task["interruptible"] = True
            task["status"] = "replaced"
            task["changed_by"] = "user_request"
            task["change_reason"] = reason
            task["private_thoughts"] = [reason]
            effect = f"把{original}替换为{task['title']}"
        elif update_type == "shorten_task":
            task["status"] = "compressed"
            task["completion"] = min(float(task.get("completion", 0.0) or 0.0), 0.7)
            task["changed_by"] = "user_request"
            task["change_reason"] = reason
            effect = f"压缩{task.get('title')}"
        elif update_type == "delay_task":
            task["status"] = "delayed"
            task["changed_by"] = "user_request"
            task["change_reason"] = reason
            effect = f"延后{task.get('title')}"
        else:
            return self._add_plan_change("user_request", update_type, target_id, False, f"暂不支持的计划变更类型：{update_type}", request_text, emotional_note, reply_text)

        change = self._add_plan_change("user_request", update_type, target_id, True, effect, request_text, emotional_note, reply_text)
        self._select_current_task()
        return change

    def _normalize_plan_update(self, target_id, update_type, replacement, reason, request_text="", reply_text=""):
        task = self._find_task(target_id)
        explicit_task = self._task_mentioned_in_request(request_text)
        if explicit_task and (not task or not self._can_change_task(task, update_type)):
            target_id = explicit_task.get("id")
            task = explicit_task

        reply_text = reply_text or ""
        if (
            update_type == "replace_task"
            and task
            and task.get("id") == "practice"
            and any(word in reply_text for word in ["不能落下", "稍微", "一会儿", "就回去", "也不能"])
        ):
            update_type = "shorten_task"
            if not replacement and "绣球花" in f"{request_text} {reply_text}":
                replacement = "去看绣球花"
            reason = f"将臣大人希望先做{replacement or '别的事'}，所以把{task.get('title')}压缩一点"

        return target_id, update_type, replacement, reason

    def _task_mentioned_in_request(self, text):
        text = text or ""
        keyword_map = [
            ("practice", ["练神乐舞", "神乐舞", "练舞"]),
            ("study", ["作业", "学习", "复习", "功课"]),
            ("night_private", ["小说", "恋爱小说"]),
            ("shrine_duty", ["神社事务", "护身符", "香油钱"]),
            ("dinner", ["晚饭", "吃饭"]),
        ]
        for task_id, keywords in keyword_map:
            if any(keyword in text for keyword in keywords):
                return self._find_task(task_id)
        return None

    def _find_task(self, task_id):
        if not self.daily_plan:
            return None
        return next((task for task in self.daily_plan.tasks if task.get("id") == task_id), None)

    def _can_change_task(self, task, update_type):
        category = task.get("category")
        task_id = task.get("id")
        if update_type == "note_preference":
            return True
        if category == "school" or task_id in ("school_morning", "school_afternoon"):
            return False
        if category == "rest" and update_type in ("skip_task", "delay_task"):
            return False
        return True

    def _mark_task_changed(self, task_id, status, completion, changed_by, reason):
        task = self._find_task(task_id)
        if not task:
            return
        task["status"] = status
        task["completion"] = completion
        task["changed_by"] = changed_by
        task["change_reason"] = reason

    def _add_plan_change(self, source, change_type, target_task_id, applied, effect_summary, request_text="", emotional_note="", reply_text=""):
        change = {
            "id": f"chg_{int(time.time() * 1000)}_{len(self.plan_changes) + 1}",
            "source": source,
            "created_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "request_text": request_text,
            "accepted": bool(applied),
            "type": change_type,
            "target_task_id": target_task_id,
            "applied": bool(applied),
            "effect_summary": effect_summary,
            "emotional_note": emotional_note,
            "reply_text": reply_text[:160] if reply_text else "",
        }
        existing = {
            (c.get("source"), c.get("type"), c.get("target_task_id"), c.get("effect_summary"))
            for c in self.plan_changes[-10:]
        }
        key = (change["source"], change["type"], change["target_task_id"], change["effect_summary"])
        if key not in existing:
            self.plan_changes.append(change)
            self.plan_changes = self.plan_changes[-20:]
        return change

    def task_context_text(self):
        self._select_current_task()
        if not self.current_task or not self.daily_plan:
            return f"当前活动：{self.activity}"
        task = self.current_task
        interrupt_text = "可以自然停下来回消息" if task.interruptible else "不方便长聊，只适合短短回应"
        status_text = ""
        if task.status not in ("planned", "active"):
            status_text = f"；任务状态：{task.status}，原因：{task.change_reason or '计划已被调整'}"
        changes_text = self.plan_changes_context_text()
        return (
            f"今日主线：{self.daily_plan.arc.theme}；情绪底色：{self.daily_plan.arc.tone}；"
            f"今天想做到的事：{self.daily_plan.arc.main_goal}。"
            f"当前任务：{task.title}（{task.start}-{task.end}，进度约{int(task.progress * 100)}%，{interrupt_text}{status_text}）。"
            f"她此刻心里想着：{task.private_thought or '把眼前的事情认真做好。'}"
            f"{changes_text}"
        )

    def plan_changes_context_text(self):
        if not self.plan_changes:
            return ""
        lines = []
        for change in self.plan_changes[-5:]:
            applied = "已执行" if change.get("applied") else "未执行"
            lines.append(f"{applied}：{change.get('effect_summary', '')}")
        return " 今天已经发生的计划变化：" + "；".join(lines)

    def tick(self):
        """推进生活。返回 None 或 (event_desc, ai_prompt, urgency)。"""
        now = time.time()
        _, game_hour, _, _ = get_game_time()
        self.ensure_daily_plan()
        self._select_current_task()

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

        if 6 <= game_hour < 22:
            self.energy = max(10, self.energy - random.uniform(0, 0.02) * self.energy_modifier)
        else:
            recovery = random.uniform(0.02, 0.05) * (2.0 - self.energy_modifier)
            self.energy = min(100, self.energy + recovery)

        idle_hours = (now - self.last_contact) / 3600
        self.loneliness = min(95, 15 + idle_hours * 12)

        hard_event = self._detect_hard_event()
        if hard_event:
            self.last_event_time = now
            self._remember_recent_event(hard_event)
            return hard_event

        elapsed = now - self.last_event_time
        if elapsed > random.uniform(1800, 7200):
            event = self._generate_task_event()
            if event:
                self.last_event_time = now
                self._remember_recent_event(event)
                return event

        if self.loneliness > 65 and random.random() < 0.05:
            task_title = self.current_task.title if self.current_task else self.activity
            event = (f"{task_title}时想念涌上心头", f"你正在{task_title}，但因为太久没有和将臣大人说话，心里变得很想念。请结合当前任务，用自然、克制又带一点想靠近的方式主动发一条消息。", 50)
            self._remember_recent_event(event)
            return event
        return None

    def _remember_recent_event(self, event):
        self.recent_events.append(event)
        if len(self.recent_events) > 20:
            self.recent_events = self.recent_events[-20:]

    def _generate_task_event(self):
        self._select_current_task()
        if not self.current_task or not self.daily_plan:
            return None
        raw_task = next((t for t in self.daily_plan.tasks if t.get("id") == self.current_task.id), None)
        if not raw_task:
            return None
        candidates = []
        triggered = self.triggered_task_events.setdefault(self.daily_plan.date, {})
        task_triggered = triggered.setdefault(self.current_task.id, [])
        for idx, item in enumerate(raw_task.get("event_pool", [])):
            desc, prompt, urgency, threshold = item
            event_key = f"{self.current_task.id}:{idx}"
            if event_key in task_triggered:
                continue
            if self.current_task.progress >= threshold:
                candidates.append((event_key, desc, prompt, urgency))
        if not candidates:
            return None
        event_key, desc, prompt, urgency = random.choice(candidates)
        task_triggered.append(event_key)
        return (desc, f"{self.task_context_text()}\n{prompt}", urgency)

    def _detect_hard_event(self):
        """检测由日期、天气、学校阶段触发的硬事件。"""
        now = time.time()
        if now - self._last_hard_event_time < 14400:
            return None
        weather = self.weather_engine.current
        season = self.calendar.get_season()
        school = self.calendar.get_school_period()
        event = None
        today_festival = self.calendar.get_today_festival()
        if today_festival:
            event = (f"今天是{today_festival}，神社里很热闹", f"今天神社的{today_festival}活动开始了，参拜的人比平时多了不少。虽然有点忙，但心情很好，想和将臣大人说说今天的热闹。", 65)
        if weather == "晴":
            rain_streak = 0
            history = self.weather_engine.history[:-1] if len(self.weather_engine.history) > 1 else self.weather_engine.history
            for entry in reversed(history):
                if entry["weather"] in ("小雨", "大雨"):
                    rain_streak += 1
                else:
                    break
            if rain_streak >= 3:
                event = ("久违的晴天，空气里还有雨水的味道", "下了好几天的雨终于停了，阳光从云缝里漏下来。整个人都觉得轻快了不少，想和将臣大人分享这份晴朗。", 55)
        if school == "考试周" and self._last_hard_event != "exam_period":
            today_md = datetime.now().strftime("%m-%d")
            if today_md in CalendarContext.EXAM_DATES:
                event = ("考试周到了，有点紧张", "考试周开始了，你有些紧张。昨晚复习到挺晚的，但总觉得还没完全准备好。想和将臣大人说说话缓解一下压力。", 70)
        if weather == "大雨" and season == "冬":
            recent_heavy = self.weather_engine.was_recently("大雨", days=7)
            if not recent_heavy:
                event = ("今天下了大雪，神社的屋顶都白了", "今年第一场雪来了，神社的屋顶覆上了一层白色。空气很安静很冷，你想叫将臣大人也看看。", 60)
        month = datetime.now().month
        day = datetime.now().day
        if (month == 4 and day == 1) or (month == 9 and day == 1):
            if self._last_hard_event != "new_semester":
                event = ("新学期开始了", "新学期开始了，换了新的教室和课程表。心里有些期待也有些不安，想和将臣大人说说新学期的事。", 55)
        if event:
            self._last_hard_event = event[0]
            self._last_hard_event_time = now
        return event

    def should_message(self, event_urgency):
        """判定芳乃是否决定发消息。"""
        now = time.time()
        idle_hours = (now - self.last_contact) / 3600
        task_bias = 0
        if self.current_task and not self.current_task.interruptible:
            task_bias = -8
        elif self.current_task and self.current_task.category in ("private", "practice"):
            task_bias = 5
        urge = event_urgency * 0.45 + self.loneliness * 0.30 + (100 - self.energy) * 0.10 + idle_hours * 0.15 + self.proactive_urge * 15 + task_bias
        if urge > 35 and random.random() > 0.25:
            if now - self.last_proactive > 7200:
                return True
        return False

    def life_state_dict(self):
        self.ensure_daily_plan()
        self._select_current_task()
        return {
            "life_state_date": self.life_state_date,
            "schema_version": 2,
            "daily_plan": {"date": self.daily_plan.date, "arc": asdict(self.daily_plan.arc), "tasks": self.daily_plan.tasks, "generated_at": self.daily_plan.generated_at},
            "current_task": asdict(self.current_task) if self.current_task else None,
            "triggered_task_events": self.triggered_task_events,
            "last_interruption": self.last_interruption,
            "interruption_state": self.interruption_state,
            "plan_changes": self.plan_changes,
        }

    def debug_life_state(self):
        state = self.life_state_dict()
        plan = state["daily_plan"]
        return {
            "life_state_date": state["life_state_date"],
            "daily_arc": plan["arc"],
            "current_task": state["current_task"],
            "today_plan": [
                {
                    "id": task.get("id"),
                    "title": task.get("title"),
                    "start": task.get("start"),
                    "end": task.get("end"),
                    "interruptible": task.get("interruptible", True),
                    "status": task.get("status", "planned"),
                    "completion": task.get("completion", 0.0),
                    "changed_by": task.get("changed_by", ""),
                    "change_reason": task.get("change_reason", ""),
                }
                for task in plan["tasks"]
            ],
            "triggered_events": state.get("triggered_task_events", {}).get(plan["date"], {}),
            "last_interruption": state.get("last_interruption"),
            "interruption_state": state.get("interruption_state", {}),
            "plan_changes": state.get("plan_changes", []),
        }
