import random
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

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

    def get_weekday_jp(self, target_date=None):
        return self.WEEKDAY_JP[(target_date or datetime.now()).weekday()]

    def get_season(self, month=None):
        if month is None:
            month = datetime.now().month
        if 3 <= month <= 5: return "春"
        if 6 <= month <= 8: return "夏"
        if 9 <= month <= 11: return "秋"
        return "冬"

    def get_school_period(self, target_date=None):
        current = target_date or datetime.now()
        today = current.strftime("%m-%d")
        if today in self.EXAM_DATES:
            return "考试周"
        month = current.month
        day = current.day
        if (month == 7 and day >= 21) or (month == 8) or (month == 9 and day <= 1):
            return "假期"
        if month == 12 and day >= 25:
            return "假期"
        return "通常"

    def get_today_festival(self, target_date=None):
        today = (target_date or datetime.now()).strftime("%m-%d")
        return self.FESTIVAL_DATES.get(today)

    def is_weekend(self, target_date=None):
        return (target_date or datetime.now()).weekday() >= 5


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


# ========== 时间工具 ==========

def _minutes(value):
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def _now_minutes():
    now = datetime.now()
    return now.hour * 60 + now.minute


# ========== 芳乃的生活引擎（简化版） ==========

class YoshinoEngine:
    """Simplified engine: owns weather/world/calendar/mood dynamics.
    Delegates all plan/event/interruption logic to LifeOrchestrator."""

    def __init__(self):
        # 情绪与状态
        self.stress = 35
        self.energy = 45
        self.mood = "平静"
        self.mood_counter = 0
        self.loneliness = 30
        self.activity = "清扫神社落叶"
        self.last_contact = 0
        self.last_event_time = time.time()
        self.last_proactive = 0
        self.last_proactive_judge = 0
        self.next_proactive_judge_after = 0
        self.last_judge_task_id = ""
        self.recent_events = []
        self.pending_event = None

        # 世界与环境
        self.world = WorldState()
        self.weather_engine = WeatherEngine()
        self.calendar = CalendarContext()

        # 情绪动力学衍生值
        self.stress_baseline = 25
        self.energy_modifier = 1.0
        self.introspection_bias = 0.0
        self.proactive_urge = 0.0

        # 硬事件去重
        self._last_hard_event = ""
        self._last_hard_event_time = 0

        # 生活编排（委托给 LifeOrchestrator）
        from src.yoshino_life.life.orchestrator import LifeOrchestrator
        self.orchestrator = LifeOrchestrator()

    # ========== 委托属性与方法 ==========

    @property
    def current_task(self):
        """返回当前任务的 dict，保持与旧代码兼容。"""
        task = self.orchestrator.current_task()
        if task:
            self.activity = task.get("title", self.activity)
        return task

    @property
    def current_task_obj(self):
        """Return the current task as a serializable dict."""
        return self.current_task

    def load_life_state(self, state):
        self.orchestrator.initialize(state.get("orchestrator", {}))

    def life_state_dict(self):
        return {"orchestrator": self.orchestrator.get_persistable_state()}

    def ensure_daily_plan(self, force=False):
        _, _, _, _ = get_game_time()
        season = self.calendar.get_season()
        school = self.calendar.get_school_period()
        festival = self.calendar.get_today_festival() or ""
        is_weekend = self.calendar.is_weekend() or school == "假期"
        self.orchestrator.build_today(
            force_rebuild=force,
            is_weekend=is_weekend,
            school_period=school,
            festival=festival,
            weather=self.weather_engine.current,
        )

    def _select_current_task(self):
        self.ensure_daily_plan()
        return self.current_task

    def note_user_interruption(self, request_text=""):
        self.orchestrator.record_interruption(request_text)

    def apply_plan_update(self, plan_update, request_text="", reply_text=""):
        return self.orchestrator.apply_plan_update(plan_update, request_text, reply_text)

    def add_future_commitment(self, date, slot_hint, title, detail, source="user_request"):
        self.orchestrator.add_future_commitment(date, slot_hint, title, detail, source)

    def cancel_future_commitment(self, date="", slot_hint="", title=""):
        return self.orchestrator.cancel_future_commitment(date, slot_hint, title)

    def pending_commitments_text(self):
        return self.orchestrator.pending_commitments_text()

    def note_user_life_request(self, request_text, effect="", reply_text=""):
        self.orchestrator.note_user_life_request(request_text, effect, reply_text)

    def task_context_text(self):
        return self.orchestrator.task_context_text()

    def today_schedule_text(self):
        return self.orchestrator.today_schedule_text()

    def preparation_prompt_data(self):
        return self.orchestrator.preparation_prompt_data()

    def planner_prompt_data(self, day=None):
        day = day or get_game_time()[0]
        target_date = None
        try:
            target_date = datetime(datetime.now().year, int(day[:2]), int(day[3:5]))
        except Exception:
            target_date = None
        school = self.calendar.get_school_period(target_date)
        festival = self.calendar.get_today_festival(target_date) or ""
        is_weekend = self.calendar.is_weekend(target_date) or school == "假期"
        return self.orchestrator.planner_prompt_data(
            day,
            is_weekend=is_weekend,
            school_period=school,
            festival=festival,
            weather=self.weather_engine.current,
            engine_state={
                "mood": self.mood,
                "stress": self.stress,
                "energy": self.energy,
                "loneliness": self.loneliness,
            },
        )

    def prepare_plan(self, day, selected_candidate_ids=None, source="rule_fallback", daily_plan=None, overwrite=False):
        target_date = None
        try:
            target_date = datetime(datetime.now().year, int(day[:2]), int(day[3:5]))
        except Exception:
            target_date = None
        school = self.calendar.get_school_period(target_date)
        is_weekend = self.calendar.is_weekend(target_date) or school == "假期"
        return self.orchestrator.prepare_plan(
            day,
            selected_candidate_ids,
            source,
            daily_plan=daily_plan,
            overwrite=overwrite,
            is_weekend=is_weekend,
            school_period=school,
        )

    def needs_next_day_preparation(self):
        return self.orchestrator.needs_next_day_preparation()

    def needs_today_preparation(self):
        return self.orchestrator.needs_today_preparation()

    def next_day_key(self):
        return self.orchestrator.next_day_key()

    def should_message(self, urgency):
        return self.orchestrator.should_message(
            urgency, self.loneliness, self.energy,
            self.last_contact, self.proactive_urge,
            self.last_proactive, self.current_task,
        )

    def commit_life_candidate(self, candidate):
        if not isinstance(candidate, dict):
            return
        if candidate.get("kind") == "hard":
            self._last_hard_event = candidate.get("event_desc", "")
            self._last_hard_event_time = time.time()
        self.last_event_time = time.time()
        self._remember_recent_event((
            candidate.get("event_desc", ""),
            candidate.get("ai_prompt", ""),
            candidate.get("urgency", 0),
        ))

    def debug_life_state(self):
        return self.orchestrator.debug_state()

    # ========== tick() — 天气/世界/情绪动态 + 事件生成委托 ==========

    def tick(self):
        """推进世界模拟。返回 None 或候选事件 dict。"""
        now = time.time()
        _, game_hour, _, _ = get_game_time()
        self.ensure_daily_plan()
        self._select_current_task()

        season = self.calendar.get_season()
        self.weather_engine.tick(season)
        self.world.set_targets_from_context(self.weather_engine.current, season, game_hour)
        self.world.tick()

        # 世界氛围 → 压力基线 / 精力修正 / 内省偏置 / 主动冲动
        h = self.world.dimensions["humidity"]
        b = self.world.dimensions["brightness"]
        q = self.world.dimensions["quietness"]
        c = self.world.dimensions["comfort"]
        self.stress_baseline = 15 + int((1 - c) * 15 + h * 10)
        self.energy_modifier = min(1.25, 1.0 + h * 0.30)
        self.introspection_bias = min(0.7, q * 0.4 + (1 - b) * 0.3)
        self.proactive_urge = min(0.4, q * 0.2 + (1 - c) * 0.2)

        # 精力：白天消耗，夜间恢复
        if 6 <= game_hour < 22:
            self.energy = max(10, self.energy - random.uniform(0, 0.02) * self.energy_modifier)
        else:
            recovery = random.uniform(0.02, 0.05) * (2.0 - self.energy_modifier)
            self.energy = min(100, self.energy + recovery)

        # 寂寞感：上次互动越久越高
        idle_hours = (now - self.last_contact) / 3600
        self.loneliness = min(95, 15 + idle_hours * 12)

        # 硬事件（日历驱动）
        hard_event = self._detect_hard_event()
        if hard_event:
            desc, prompt, urgency = hard_event
            return {
                "kind": "hard",
                "event_desc": desc,
                "ai_prompt": prompt,
                "urgency": urgency,
            }

        # 任务事件（委托给 orchestrator）
        elapsed = now - self.last_event_time
        if elapsed > random.uniform(1800, 7200):
            event = self.orchestrator.peek_task_event()
            if event:
                return event

        # 寂寞感驱动的主动事件
        if self.loneliness > 65 and random.random() < 0.05:
            task = self.current_task
            task_title = task.get("title") if task and isinstance(task, dict) else self.activity
            event = (
                f"{task_title}时想念涌上心头",
                f"你正在{task_title}，但因为太久没有和将臣大人说话，心里变得很想念。请结合当前任务，用自然、克制又带一点想靠近的方式主动发一条消息。",
                50,
            )
            desc, prompt, urgency = event
            return {
                "kind": "feeling",
                "event_desc": desc,
                "ai_prompt": prompt,
                "urgency": urgency,
            }
        return None

    def _remember_recent_event(self, event):
        self.recent_events.append(event)
        if len(self.recent_events) > 20:
            self.recent_events = self.recent_events[-20:]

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
            event = (
                f"今天是{today_festival}，神社里很热闹",
                f"今天神社的{today_festival}活动开始了，参拜的人比平时多了不少。虽然有点忙，但心情很好，想和将臣大人说说今天的热闹。",
                65,
            )

        if weather == "晴":
            rain_streak = 0
            history = self.weather_engine.history[:-1] if len(self.weather_engine.history) > 1 else self.weather_engine.history
            for entry in reversed(history):
                if entry["weather"] in ("小雨", "大雨"):
                    rain_streak += 1
                else:
                    break
            if rain_streak >= 3:
                event = (
                    "久违的晴天，空气里还有雨水的味道",
                    "下了好几天的雨终于停了，阳光从云缝里漏下来。整个人都觉得轻快了不少，想和将臣大人分享这份晴朗。",
                    55,
                )

        if school == "考试周" and self._last_hard_event != "exam_period":
            today_md = datetime.now().strftime("%m-%d")
            if today_md in CalendarContext.EXAM_DATES:
                event = (
                    "考试周到了，有点紧张",
                    "考试周开始了，你有些紧张。昨晚复习到挺晚的，但总觉得还没完全准备好。想和将臣大人说说话缓解一下压力。",
                    70,
                )

        if weather == "大雨" and season == "冬":
            recent_heavy = self.weather_engine.was_recently("大雨", days=7)
            if not recent_heavy:
                event = (
                    "今天下了大雪，神社的屋顶都白了",
                    "今年第一场雪来了，神社的屋顶覆上了一层白色。空气很安静很冷，你想叫将臣大人也看看。",
                    60,
                )

        month = datetime.now().month
        day = datetime.now().day
        if (month == 4 and day == 1) or (month == 9 and day == 1):
            if self._last_hard_event != "new_semester":
                event = (
                    "新学期开始了",
                    "新学期开始了，换了新的教室和课程表。心里有些期待也有些不安，想和将臣大人说说新学期的事。",
                    55,
                )

        return event
