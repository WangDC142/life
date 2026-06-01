"""Life orchestrator — owns all thread/plan/modification/interruption state.

Produces TodaySnapshot on demand. Does NOT touch engine mood/weather/world fields.
"""

import random
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from life_engine import _minutes, _now_minutes, get_game_time
from story_data import (
    EVENT_POOLS,
    THREAD_REGISTRY,
    ThreadDef,
    StoryBeat,
    get_template,
    pick_arc,
)


# ---- Persistable State Dataclasses ----

@dataclass
class ThreadProgress:
    """Mutable state for one active or background thread."""
    thread_id: str
    stage: int = 0
    status: str = "active"       # "active" | "background" | "completed"
    priority_boost: int = 0
    started_on: str = ""
    last_advanced_on: str = ""
    user_influence: list = field(default_factory=list)
    history: list = field(default_factory=list)

    @property
    def effective_priority(self) -> int:
        defn = THREAD_REGISTRY.get(self.thread_id)
        base = defn.priority if defn else 50
        return min(100, base + self.priority_boost)

    def current_beat(self) -> Optional[StoryBeat]:
        defn = THREAD_REGISTRY.get(self.thread_id)
        if not defn:
            return None
        idx = min(self.stage, len(defn.beats) - 1)
        return defn.beats[idx] if defn.beats else None

    def is_completed(self) -> bool:
        defn = THREAD_REGISTRY.get(self.thread_id)
        return self.status == "completed" or (defn and self.stage >= len(defn.beats))


@dataclass
class PlanModification:
    """A recorded plan change — immutable once created."""
    id: str
    created_at: str
    source: str                # "user_request" | "chat_duration" | "life_request"
    scope: str                 # "today_only" | "thread_affecting"
    change_type: str           # "skip_task" | "replace_task" | "shorten_task" | "delay_task" | "note_preference"
    target_task_id: str
    applied: bool
    effect_summary: str
    request_text: str = ""
    emotional_note: str = ""
    reply_text: str = ""
    thread_id: str = ""


@dataclass
class FutureCommitment:
    id: str                    # uuid
    date: str                  # "06月02日"
    slot_hint: str             # task_id 或 "flexible"
    title: str
    detail: str
    source: str = "user_request"
    created_at: str = ""
    fulfilled: bool = False


@dataclass
class InterruptionRecord:
    """Read-only record of a user interruption."""
    task_id: str
    task_title: str
    timestamp: str
    message_count: int = 1
    interrupted_minutes: int = 0
    impact: str = "light"
    note: str = ""


@dataclass
class TodaySnapshot:
    """Computed snapshot of today's plan — rebuilt when modifications change."""
    date: str
    theme: str
    tone: str
    main_goal: str
    generation_source: str
    generation_time: str
    tasks: list                 # list of dicts (serializable task state)
    current_task_index: int = 0

    def current_index(self) -> int:
        now_min = _now_minutes()
        for i, task in enumerate(self.tasks):
            start = _minutes(task.get("start", "00:00"))
            end = _minutes(task.get("end", "00:00"))
            if end <= start:
                end = 24 * 60
            if start <= now_min < end:
                return i
        return max(0, len(self.tasks) - 1)

    def current_task(self) -> Optional[dict]:
        idx = self.current_index()
        self.current_task_index = idx
        if 0 <= idx < len(self.tasks):
            return self.tasks[idx]
        if self.tasks:
            return self.tasks[-1]
        return None

    def find_task(self, task_id: str) -> Optional[dict]:
        return next((t for t in self.tasks if t.get("id") == task_id), None)


# ---- LifeOrchestrator ----

class LifeOrchestrator:
    """Owns all mutable life state. Produces TodaySnapshot on demand."""

    def __init__(self):
        self.active_threads: list[ThreadProgress] = []
        self.background_thread: Optional[ThreadProgress] = None
        self.plan_modifications: list[PlanModification] = []
        self.future_commitments: list[FutureCommitment] = []
        self.interruption_log: list[InterruptionRecord] = []
        self.prepared_plans: dict = {}
        self.recent_life_history: list = []

        self._today_snapshot: Optional[TodaySnapshot] = None
        self._triggered_events: dict = {}  # date -> {task_id: [event_keys]}
        self._today_date = ""

    # ---- Initialization / Serialization ----

    def initialize(self, state: dict):
        """Load persisted state. Old format (no fields) -> fresh init."""
        if not isinstance(state, dict):
            state = {}
        self.active_threads = [
            ThreadProgress(**t) for t in state.get("active_threads", []) if isinstance(t, dict)
        ]
        bt = state.get("background_thread")
        self.background_thread = ThreadProgress(**bt) if isinstance(bt, dict) else None
        self.plan_modifications = [
            PlanModification(**m) for m in state.get("plan_modifications", []) if isinstance(m, dict)
        ]
        self.future_commitments = [
            FutureCommitment(**c) for c in state.get("future_commitments", []) if isinstance(c, dict)
        ]
        self.interruption_log = [
            InterruptionRecord(**r) for r in state.get("interruption_log", []) if isinstance(r, dict)
        ]
        self.prepared_plans = state.get("prepared_plans", {}) or {}
        self.recent_life_history = state.get("recent_life_history", []) or []
        self._today_snapshot = None
        self._ensure_threads()

    def to_dict(self) -> dict:
        return {
            "active_threads": [asdict(t) for t in self.active_threads],
            "background_thread": asdict(self.background_thread) if self.background_thread else None,
            "plan_modifications": [asdict(m) for m in self.plan_modifications],
            "future_commitments": [asdict(c) for c in self.future_commitments],
            "interruption_log": [asdict(r) for r in self.interruption_log],
            "prepared_plans": self.prepared_plans,
            "recent_life_history": self.recent_life_history[-20:],
        }

    def get_persistable_state(self) -> dict:
        self.build_today()
        return self.to_dict()

    # ---- Thread Management ----

    def _ensure_threads(self):
        today = get_game_time()[0]
        if not self.active_threads:
            self.active_threads = [
                ThreadProgress(thread_id="festival_practice", status="active", started_on=today),
                ThreadProgress(thread_id="school_work", status="active", started_on=today),
            ]
        self.active_threads = [t for t in self.active_threads if t.status == "active"][:2]
        known_ids = {t.thread_id for t in self.active_threads}
        if not self.background_thread or self.background_thread.is_completed():
            available = [tid for tid in THREAD_REGISTRY if tid not in known_ids]
            if available:
                self.background_thread = ThreadProgress(
                    thread_id=available[0], status="background", started_on=today
                )

    def _find_thread(self, thread_id: str) -> Optional[ThreadProgress]:
        for t in self.active_threads:
            if t.thread_id == thread_id:
                return t
        if self.background_thread and self.background_thread.thread_id == thread_id:
            return self.background_thread
        return None

    def _promote_thread(self, thread_id: str):
        if any(t.thread_id == thread_id for t in self.active_threads):
            return
        if not self.background_thread or self.background_thread.thread_id != thread_id:
            return
        promoted = self.background_thread
        promoted.status = "active"
        if len(self.active_threads) >= 2:
            demoted = min(self.active_threads, key=lambda t: t.effective_priority)
            self.active_threads = [t for t in self.active_threads if t.thread_id != demoted.thread_id]
            demoted.status = "background"
            self.background_thread = demoted
        else:
            self.background_thread = None
        self.active_threads.append(promoted)

    def _rotate_completed(self):
        self.active_threads = [t for t in self.active_threads if not t.is_completed()]
        if self.background_thread and self.background_thread.is_completed():
            self.background_thread = None
        if self.background_thread and len(self.active_threads) < 2:
            self.background_thread.status = "active"
            self.active_threads.append(self.background_thread)
            self.background_thread = None
        used = {t.thread_id for t in self.active_threads}
        used.update(r.get("thread_id", "") for r in self.recent_life_history[-4:])
        available = [tid for tid in THREAD_REGISTRY if tid not in used]
        if available and not self.background_thread:
            self.background_thread = ThreadProgress(
                thread_id=available[0], status="background",
                started_on=get_game_time()[0]
            )

    # ---- TodaySnapshot Building ----

    def build_today(self, force_rebuild=False,
                    is_weekend=False, school_period="通常", festival="", weather="晴") -> TodaySnapshot:
        """Build (or return cached) TodaySnapshot from template + threads + modifications."""
        today = get_game_time()[0]
        if not force_rebuild and self._today_snapshot and self._today_snapshot.date == today:
            return self._today_snapshot

        self._ensure_threads()

        slots = get_template(is_weekend, festival, school_period, weather)
        tasks = self._build_tasks_from_slots(slots)
        theme, tone, main_goal = pick_arc(is_weekend, school_period, festival, weather)

        # Apply future commitments first, then today modifications (mods override)
        self._apply_commitments(tasks)
        self._apply_modifications(tasks)

        # Find current task index. Even skipped slots still own their time range;
        # current_task() turns that slot into temporary rest for conversation.
        now_min = _now_minutes()
        current_idx = None
        for i, t in enumerate(tasks):
            start = _minutes(t["start"])
            end = _minutes(t["end"])
            if end <= start:
                end = 24 * 60
            if start <= now_min < end:
                current_idx = i
                break
        if current_idx is None:
            current_idx = max(0, len(tasks) - 1)

        self._today_snapshot = TodaySnapshot(
            date=today,
            theme=theme,
            tone=tone,
            main_goal=main_goal,
            generation_source="rule_fallback",
            generation_time=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            tasks=tasks,
            current_task_index=current_idx,
        )
        self._today_date = today
        return self._today_snapshot

    def _build_tasks_from_slots(self, slots) -> list:
        tasks = []
        for s in slots:
            t = {
                "id": s.task_id,
                "title": s.title,
                "start": s.start,
                "end": s.end,
                "category": s.category,
                "interruptible": s.interruptible,
                "private_thoughts": list(s.private_thoughts),
                "event_pool": list(EVENT_POOLS.get(s.task_id, [])),
                "status": "planned",
                "completion": 0.0,
                "changed_by": "",
                "change_reason": "",
                "thread_id": "",
                "variation_reason": "",
            }
            tasks.append(t)

        # Inject active thread beats into matching slots
        for thread in self.active_threads:
            beat = thread.current_beat()
            if not beat:
                continue
            task = next((t for t in tasks if t["id"] == beat.preferred_slot), None)
            if not task:
                continue
            task["title"] = beat.title
            task["thread_id"] = thread.thread_id
            task["variation_reason"] = beat.private_thought
            task["private_thoughts"] = [beat.private_thought]
            thread_title = THREAD_REGISTRY[thread.thread_id].title
            beat_event = (
                beat.event,
                "今天正在推进" + thread_title + "。" + beat.event + "。如要分享，只陈述已经发生的事实。",
                48,
                0.55,
            )
            task["event_pool"] = [beat_event]
        return tasks

    def _apply_modifications(self, tasks: list):
        today = get_game_time()[0]
        today_mods = [
            m for m in self.plan_modifications
            if m.applied and self._mod_date(m) == today
        ]
        for mod in today_mods:
            task = next((t for t in tasks if t["id"] == mod.target_task_id), None)
            if not task:
                continue
            if mod.change_type == "skip_task":
                task["status"] = "skipped"
                task["changed_by"] = mod.source
                task["change_reason"] = mod.effect_summary
            elif mod.change_type == "replace_task":
                replacement = "休息一下"
                if "改为" in mod.effect_summary:
                    replacement = mod.effect_summary.split("改为", 1)[-1].strip()
                task["title"] = replacement
                task["category"] = "rest"
                task["status"] = "replaced"
                task["changed_by"] = mod.source
                task["change_reason"] = mod.effect_summary
            elif mod.change_type == "shorten_task":
                task["status"] = "compressed"
                task["completion"] = min(float(task.get("completion", 0.0) or 0.0), 0.7)
                task["changed_by"] = mod.source
                task["change_reason"] = mod.effect_summary
            elif mod.change_type == "delay_task":
                task["status"] = "delayed"
                task["changed_by"] = mod.source
                task["change_reason"] = mod.effect_summary

    @staticmethod
    def _mod_date(mod) -> str:
        try:
            return datetime.strptime(mod.created_at, "%Y-%m-%dT%H:%M:%S").strftime("%m月%d日")
        except Exception:
            return ""

    @staticmethod
    def _normalize_date(d: str) -> str:
        """Normalize date strings like '06月2日' -> '06月02日'."""
        m = re.match(r"(\d{1,2})月(\d{1,2})日", d.strip())
        if not m:
            return d.strip()
        return f"{int(m.group(1)):02d}月{int(m.group(2)):02d}日"

    def add_future_commitment(self, date, slot_hint, title, detail, source="user_request"):
        date = self._normalize_date(date)
        slot_hint = slot_hint.strip() or "flexible"
        # Dedup by slot_hint: replace existing unfulfilled commitment with same slot
        for i, c in enumerate(self.future_commitments):
            if not c.fulfilled and c.slot_hint == slot_hint:
                self.future_commitments[i] = FutureCommitment(
                    id=f"fc_{int(time.time() * 1000)}",
                    date=date, slot_hint=slot_hint, title=title, detail=detail,
                    source=source, created_at=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                )
                self._today_snapshot = None
                return
        fc = FutureCommitment(
            id=f"fc_{int(time.time() * 1000)}",
            date=date, slot_hint=slot_hint, title=title, detail=detail,
            source=source, created_at=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        )
        self.future_commitments.append(fc)
        self._today_snapshot = None

    def cancel_future_commitment(self, date="", slot_hint="", title=""):
        date = self._normalize_date(date) if date else ""
        slot_hint = (slot_hint or "").strip()
        title = (title or "").strip()
        # Exact match by date + slot_hint
        if date and slot_hint:
            for i, c in enumerate(self.future_commitments):
                if not c.fulfilled and c.date == date and c.slot_hint == slot_hint:
                    self.future_commitments.pop(i)
                    self._today_snapshot = None
                    return True
        # Date empty but slot_hint clear: cancel most recent unfulfilled for that slot
        if not date and slot_hint:
            for i in range(len(self.future_commitments) - 1, -1, -1):
                c = self.future_commitments[i]
                if not c.fulfilled and c.slot_hint == slot_hint:
                    self.future_commitments.pop(i)
                    self._today_snapshot = None
                    return True
        # Title only: conservative match
        if title and not date and not slot_hint:
            for i in range(len(self.future_commitments) - 1, -1, -1):
                c = self.future_commitments[i]
                if not c.fulfilled and title in c.title:
                    self.future_commitments.pop(i)
                    self._today_snapshot = None
                    return True
        return False

    def pending_commitments_text(self) -> str:
        pending = [c for c in self.future_commitments if not c.fulfilled]
        if not pending:
            return "（无）"
        lines = []
        for c in sorted(pending, key=lambda x: x.date):
            date_label = c.date
            try:
                created_label = datetime.strptime(c.created_at, "%Y-%m-%dT%H:%M:%S").strftime("%m月%d日")
            except Exception:
                created_label = "未知"
            lines.append(f"- {date_label} ({c.slot_hint}): {c.title} [{created_label}约定]")
        return "\n".join(lines)

    def _apply_commitments(self, tasks: list):
        today = get_game_time()[0]
        for c in self.future_commitments:
            if c.fulfilled or c.date != today:
                continue
            task = next((t for t in tasks if t["id"] == c.slot_hint), None)
            if not task and c.slot_hint == "flexible":
                task = next((
                    t for t in tasks
                    if t.get("category") not in ("school", "rest", "home", "commute")
                    and t.get("status") == "planned"
                ), None)
            if not task:
                continue
            task["title"] = c.title
            task["private_thoughts"] = [c.detail]
            task["event_pool"].append((c.title, c.detail, 55, 0.35))
            task["changed_by"] = "future_commitment"
            c.fulfilled = True

    # ---- Public API: current_task ----

    def current_task(self) -> Optional[dict]:
        snap = self.build_today()
        task = snap.current_task()
        if not task:
            return None
        # Compute live progress
        now_min = _now_minutes()
        start = _minutes(task.get("start", "00:00"))
        end = _minutes(task.get("end", "00:00"))
        if end <= start:
            end = 24 * 60
        progress = 1.0 if end == start else (now_min - start) / (end - start)
        progress = max(0.0, min(1.0, progress))
        result = dict(task)
        result["completion"] = round(progress, 3)
        if result.get("status") == "skipped":
            original_title = result.get("title", "")
            reason = result.get("change_reason") or "原本的安排已经取消"
            result["original_title"] = original_title
            result["title"] = "临时休息"
            result["category"] = "rest"
            result["interruptible"] = True
            result["event_pool"] = []
            result["private_thoughts"] = [
                f"{original_title}已经不做了，现在把这段时间空出来缓一缓。"
            ]
            result["status"] = "free"
            result["change_reason"] = reason
            return result
        if result.get("status") not in ("skipped", "compressed", "delayed", "replaced"):
            result["status"] = "active"
        return result

    # ---- Public API: Plan Updates ----

    def apply_plan_update(self, plan_update: dict, request_text="", reply_text="") -> Optional[dict]:
        """Record a plan modification. Returns serialized change or None."""
        if not isinstance(plan_update, dict):
            return None
        update_type = (plan_update.get("type") or "none").strip()
        if update_type in ("", "none"):
            return None

        accepted = bool(plan_update.get("accepted"))
        target_id = plan_update.get("target_task_id") or plan_update.get("target") or ""
        if target_id in ("", "current", "当前任务"):
            task = self.current_task()
            target_id = task["id"] if task else ""

        reason = plan_update.get("reason") or "和将臣大人聊天后调整计划"
        emotional_note = plan_update.get("emotional_note") or ""
        replacement = plan_update.get("replacement_title") or plan_update.get("replacement") or ""
        thread_id = self._thread_for_request(request_text)

        if update_type == "note_preference":
            mod = self._add_mod("user_request", "today_only", update_type, target_id, True,
                                reason, request_text, emotional_note, reply_text, thread_id)
            self._record_influence(thread_id, request_text, reason)
            return mod

        if not accepted:
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 reason, request_text, emotional_note, reply_text, thread_id)

        snap = self.build_today()
        task = snap.find_task(target_id)
        if not task:
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 "没有找到可调整的任务", request_text, reply_text=reply_text, thread_id=thread_id)
        if not self._can_change(task, update_type):
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 f"{task.get('title')}不能随便取消或替换", request_text, reply_text=reply_text, thread_id=thread_id)

        scope = "thread_affecting" if thread_id else "today_only"

        if update_type == "skip_task":
            effect = f"跳过{task.get('title')}"
            if replacement:
                effect += f"，改为{replacement}"
        elif update_type == "replace_task":
            effect = f"把{task.get('title')}替换为{replacement or '休息一下'}"
        elif update_type == "shorten_task":
            effect = f"压缩{task.get('title')}"
        elif update_type == "delay_task":
            effect = f"延后{task.get('title')}"
        else:
            return self._add_mod("user_request", scope, update_type, target_id, False,
                                 f"暂不支持的计划变更类型：{update_type}", request_text)

        mod = self._add_mod("user_request", scope, update_type, target_id, True,
                            effect, request_text, emotional_note, reply_text, thread_id)
        self._record_influence(thread_id or task.get("thread_id", ""), request_text, effect)
        self._today_snapshot = None   # invalidate cache
        return mod

    def _add_mod(self, source, scope, change_type, target_id, applied, effect,
                 request_text="", emotional_note="", reply_text="", thread_id="") -> dict:
        mod = PlanModification(
            id=f"chg_{int(time.time() * 1000)}_{len(self.plan_modifications) + 1}",
            created_at=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            source=source,
            scope=scope,
            change_type=change_type,
            target_task_id=target_id,
            applied=applied,
            effect_summary=effect,
            request_text=request_text,
            emotional_note=emotional_note,
            reply_text=reply_text[:160] if reply_text else "",
            thread_id=thread_id,
        )
        existing = {(m.source, m.change_type, m.target_task_id, m.effect_summary)
                     for m in self.plan_modifications[-10:]}
        key = (mod.source, mod.change_type, mod.target_task_id, mod.effect_summary)
        if key not in existing:
            self.plan_modifications.append(mod)
            self.plan_modifications = self.plan_modifications[-20:]
        return asdict(mod)

    @staticmethod
    def _can_change(task: dict, update_type: str) -> bool:
        category = task.get("category")
        task_id = task.get("id")
        if update_type == "note_preference":
            return True
        if category == "school" or task_id in ("school_morning", "school_afternoon"):
            return False
        if category == "rest" and update_type in ("skip_task", "delay_task"):
            return False
        return True

    @staticmethod
    def _thread_for_request(text: str) -> str:
        text = text or ""
        mappings = [
            ("photo_discovery", ("照片", "拍", "绣球花", "庭院", "景色", "商店街", "商业街", "咖啡店", "新开的店", "新店", "放学路上")),
            ("festival_practice", ("神乐舞", "练舞", "祭典")),
            ("school_work", ("作业", "考试", "学习", "课")),
            ("shrine_errand", ("神社", "御守", "护身符", "香油钱")),
        ]
        for tid, terms in mappings:
            if any(term in text for term in terms):
                return tid
        return ""

    def _record_influence(self, thread_id: str, request_text: str, effect: str):
        if not thread_id:
            return
        thread = self._find_thread(thread_id)
        if thread is None and thread_id in THREAD_REGISTRY:
            self.background_thread = ThreadProgress(
                thread_id=thread_id, status="background", started_on=get_game_time()[0]
            )
            thread = self.background_thread
        if thread is None and self.background_thread and self.background_thread.thread_id == thread_id:
            if len(self.active_threads) < 2:
                self.background_thread.status = "active"
                self.active_threads.append(self.background_thread)
                self.background_thread = None
                self._ensure_threads()
            else:
                self.background_thread.priority_boost = max(self.background_thread.priority_boost, 25)
        if not thread:
            return
        entry = {
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "request": request_text[:120],
            "effect": effect[:120],
        }
        if thread.user_influence and thread.user_influence[-1].get("request") == entry["request"]:
            return
        thread.user_influence.append(entry)
        thread.user_influence = thread.user_influence[-5:]
        thread.priority_boost = min(100, thread.priority_boost + 10)

    # ---- Public API: Life Requests (no hardcoded backdoor) ----

    def note_user_life_request(self, request_text="", effect="", reply_text=""):
        thread_id = self._thread_for_request(request_text)
        if not thread_id:
            return
        text = request_text or ""
        markers = ("想看", "看看", "拍", "发张", "帮我", "别", "先", "以后", "记得", "加油", "去", "顺路", "绕去", "逛")
        if not any(m in text for m in markers):
            return
        if reply_text and any(m in reply_text for m in ("没办法", "不方便", "下次", "改天")):
            return
        self._record_influence(thread_id, request_text, effect)

    # ---- Public API: Interruption Recording ----

    def record_interruption(self, request_text=""):
        task = self.current_task()
        if not task:
            return
        now = datetime.now()
        ts = now.strftime("%Y-%m-%dT%H:%M:%S")

        if self.interruption_log:
            last = self.interruption_log[-1]
            if last.task_id == task["id"]:
                try:
                    dt = datetime.strptime(last.timestamp, "%Y-%m-%dT%H:%M:%S")
                    continued = (now - dt).total_seconds() <= 15 * 60
                except ValueError:
                    continued = False
                if continued:
                    minutes = int((now - datetime.strptime(
                        self.interruption_log[-1].timestamp,
                        "%Y-%m-%dT%H:%M:%S"
                    )).total_seconds() / 60)
                    record = InterruptionRecord(
                        task_id=task["id"],
                        task_title=task["title"],
                        timestamp=ts,
                        message_count=last.message_count + 1,
                        interrupted_minutes=last.interrupted_minutes + minutes,
                        impact=self._compute_impact(task, last.interrupted_minutes + minutes),
                    )
                    self.interruption_log[-1] = record
                    return

        record = InterruptionRecord(
            task_id=task["id"],
            task_title=task["title"],
            timestamp=ts,
            message_count=1,
            interrupted_minutes=0,
            impact="light",
        )
        self.interruption_log.append(record)
        self.interruption_log = self.interruption_log[-20:]

    @staticmethod
    def _compute_impact(task: dict, minutes: int) -> str:
        if minutes < 10:
            return "light"
        category = task.get("category", "")
        if category in ("school", "rest"):
            return "distracted"
        if category in ("practice", "study", "shrine") and minutes >= 25:
            return "compressed"
        if category in ("practice", "study", "shrine"):
            return "delayed"
        return "light"

    # ---- Event Generation ----

    def peek_task_event(self):
        """Return a candidate task event without mutating thread/event progress."""
        task = self.current_task()
        snap = self._today_snapshot
        if not task or not snap:
            return None
        if task.get("status") == "free":
            return None

        raw = snap.find_task(task["id"])
        if not raw:
            return None
        if raw.get("status") == "skipped":
            return None

        candidates = []
        recent_texts = {r.get("event", "") for r in self.recent_life_history[-10:]}
        triggered = self._triggered_events.get(snap.date, {})
        task_triggered = triggered.get(task["id"], [])

        now_min = _now_minutes()
        start = _minutes(task.get("start", "00:00"))
        end = _minutes(task.get("end", "00:00"))
        if end <= start:
            end = 24 * 60
        progress = 1.0 if end == start else (now_min - start) / (end - start)
        progress = max(0.0, min(1.0, progress))

        for idx, item in enumerate(raw.get("event_pool", [])):
            desc, prompt, urgency, threshold = item
            event_key = f"{task['id']}:{idx}"
            if event_key in task_triggered:
                continue
            if not raw.get("thread_id") and desc in recent_texts:
                continue
            if progress >= threshold:
                candidates.append((event_key, desc, prompt, urgency))

        if not candidates:
            return None

        event_key, desc, prompt, urgency = random.choice(candidates)
        return {
            "event_key": event_key,
            "event_desc": desc,
            "ai_prompt": prompt,
            "urgency": urgency,
            "task_id": task["id"],
            "thread_id": raw.get("thread_id", ""),
            "date": snap.date,
        }

    def commit_task_event(self, candidate):
        """Commit a previously peeked task event after it becomes user-visible."""
        if not isinstance(candidate, dict):
            return
        event_key = candidate.get("event_key", "")
        task_id = candidate.get("task_id", "")
        desc = candidate.get("event_desc", "")
        date = candidate.get("date", "")
        if not event_key or not task_id or not desc or not date:
            return
        triggered = self._triggered_events.setdefault(date, {})
        task_triggered = triggered.setdefault(task_id, [])
        if event_key not in task_triggered:
            task_triggered.append(event_key)
        thread_id = candidate.get("thread_id", "")
        if thread_id:
            self._advance_thread(thread_id, desc)
        else:
            self.recent_life_history.append({
                "day": date,
                "thread_id": "",
                "thread_title": "",
                "step_id": task_id,
                "event": desc,
                "signature": f"daily:{desc}",
            })
            self.recent_life_history = self.recent_life_history[-20:]

    def generate_task_event(self):
        """Generate and immediately commit an event. Kept for compatibility."""
        candidate = self.peek_task_event()
        if not candidate:
            return None
        self.commit_task_event(candidate)
        return (candidate["event_desc"], candidate["ai_prompt"], candidate["urgency"])

    def _advance_thread(self, thread_id: str, event_desc: str):
        thread = self._find_thread(thread_id)
        if not thread:
            return
        today = get_game_time()[0]
        if thread.last_advanced_on == today:
            return
        beat = thread.current_beat()
        if not beat:
            return
        record = {
            "day": today,
            "thread_id": thread_id,
            "thread_title": THREAD_REGISTRY[thread_id].title,
            "step_id": beat.id,
            "event": event_desc,
            "signature": f"{thread_id}:{beat.id}",
        }
        thread.history.append(record)
        thread.history = thread.history[-10:]
        thread.last_advanced_on = today
        thread.stage += 1
        defn = THREAD_REGISTRY[thread_id]
        if thread.stage >= len(defn.beats):
            thread.status = "completed"
        self.recent_life_history.append(record)
        self.recent_life_history = self.recent_life_history[-20:]
        self._rotate_completed()

    # ---- Context Text (for prompt building) ----

    def task_context_text(self) -> str:
        snap = self.build_today()
        task = self.current_task()
        if not task:
            return f"今日主题：{snap.theme}"

        now_min = _now_minutes()
        start = _minutes(task.get("start", "00:00"))
        end = _minutes(task.get("end", "00:00"))
        if end <= start:
            end = 24 * 60
        progress = 1.0 if end == start else (now_min - start) / (end - start)
        progress = max(0.0, min(1.0, progress))

        interrupt_text = "可以自然停下来回消息" if task.get("interruptible", True) else "不方便长聊，只适合短短回应"
        status_text = ""
        if task.get("status") not in ("planned", "active"):
            status_text = f"；任务状态：{task['status']}，原因：{task.get('change_reason', '计划已被调整')}"

        thread_text = self._thread_context_text(task.get("thread_id", ""))
        variation_text = f" 今日变化原因：{task.get('variation_reason', '')}。" if task.get("variation_reason") else ""
        changes_text = self._plan_changes_text()

        return (
            f"今日主线：{snap.theme}；情绪底色：{snap.tone}；"
            f"今天想做到的事：{snap.main_goal}。"
            f"当前任务：{task['title']}（{task.get('start', '')}-{task.get('end', '')}，进度约{int(progress * 100)}%，{interrupt_text}{status_text}）。"
            f"她此刻心里想着：{(task.get('private_thoughts') or ['把眼前的事情认真做好。'])[0]}"
            f"{thread_text}{variation_text}"
            f"{changes_text}"
        )

    def _thread_context_text(self, thread_id: str) -> str:
        if not thread_id:
            return ""
        thread = self._find_thread(thread_id)
        if not thread:
            return ""
        beat = thread.current_beat()
        stage_num = thread.stage + 1
        defn = THREAD_REGISTRY.get(thread_id)
        result = " 这项安排属于持续事项" + str(defn.title if defn else thread_id) + "第" + str(stage_num) + "步"
        if beat:
            result += "，正在做：" + str(beat.title) + "。"
        if thread.user_influence:
            result += " 将臣大人曾推动这件事：" + str(thread.user_influence[-1].get('effect', '')) + "。"
        return result

    def _plan_changes_text(self) -> str:
        today_mods = [m for m in self.plan_modifications][-5:]
        if not today_mods:
            return ""
        parts = []
        for m in today_mods:
            applied = "已执行" if m.applied else "未执行"
            parts.append(f"{applied}：{m.effect_summary}")
        return " 今天已经发生的计划变化：" + "；".join(parts)

    def today_schedule_text(self) -> str:
        snap = self.build_today()
        lines = []
        for task in snap.tasks:
            tid = task["id"]
            title = task["title"]
            start = task.get("start", "")
            end = task.get("end", "")
            cat = task.get("category", "")
            status = task.get("status", "planned")

            if cat == "school" or tid in ("school_morning", "school_afternoon"):
                changeable = "不可取消"
            elif cat == "rest":
                changeable = "不可跳过"
            else:
                changeable = "可调整"

            marker = ""
            if status not in ("planned", "active"):
                marker = " [已" + status + "]"

            lines.append(tid + " | " + title + " | " + start + "-" + end + " | " + changeable + marker)
        return "\n".join(lines)

    # ---- Preparation (next-day planning) ----

    def preparation_candidates(self, day: str) -> list:
        self._ensure_threads()
        results = []
        recent_signatures = {r.get("signature", "") for r in self.recent_life_history[-5:]}
        for thread in self.active_threads:
            beat = thread.current_beat()
            if not beat:
                continue
            results.append({
                "id": beat.id,
                "thread_id": thread.thread_id,
                "thread_title": THREAD_REGISTRY[thread.thread_id].title,
                "task_id": beat.preferred_slot,
                "title": beat.title,
                "reason": beat.private_thought,
                "event": beat.event,
                "priority": thread.effective_priority,
                "recently_used": f"{thread.thread_id}:{beat.id}" in recent_signatures,
            })
        if self.background_thread:
            beat = self.background_thread.current_beat()
            if beat:
                bg_priority = self.background_thread.effective_priority
                if not self.background_thread.user_influence:
                    bg_priority -= 15
                results.append({
                    "id": beat.id,
                    "thread_id": self.background_thread.thread_id,
                    "thread_title": THREAD_REGISTRY[self.background_thread.thread_id].title,
                    "task_id": beat.preferred_slot,
                    "title": beat.title,
                    "reason": beat.private_thought,
                    "event": beat.event,
                    "priority": bg_priority,
                    "recently_used": False,
                })
        return results

    def prepare_plan(self, day: str, selected_candidate_ids=None, source="rule_fallback") -> dict:
        if day in self.prepared_plans:
            return self.prepared_plans[day]
        candidates = self.preparation_candidates(day)
        selected_ids = set(selected_candidate_ids or [])
        selected = [c for c in candidates if c["id"] in selected_ids]
        if not selected:
            selected = sorted(candidates, key=lambda c: (c.get("recently_used", False), -c.get("priority", 50)))[:2]
            source = "rule_fallback"
        selected = selected[:2]

        # Promote background thread if selected
        sel_thread_ids = {c.get("thread_id") for c in selected}
        for tid in sel_thread_ids:
            if self.background_thread and self.background_thread.thread_id == tid:
                self._promote_thread(tid)

        plan = {
            "date": day,
            "selected_threads": [
                {"thread_id": c["thread_id"], "beat_id": c["id"], "title": c["title"]}
                for c in selected
            ],
            "source": source,
            "prepared_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.prepared_plans[day] = plan
        return plan

    def needs_next_day_preparation(self) -> bool:
        return datetime.now().hour >= 21 and self.next_day_key() not in self.prepared_plans

    def next_day_key(self) -> str:
        return (datetime.now() + timedelta(days=1)).strftime("%m月%d日")

    def preparation_prompt_data(self) -> dict:
        day = self.next_day_key()
        return {"day": day, "candidates": self.preparation_candidates(day)}

    # ---- Should Message ----

    @staticmethod
    def should_message(urgency, loneliness, energy, last_contact, proactive_urge,
                       last_proactive, current_task_dict) -> bool:
        now = time.time()
        idle_hours = (now - last_contact) / 3600 if last_contact else 24
        task_bias = 0
        if current_task_dict and not current_task_dict.get("interruptible", True):
            task_bias = -8
        elif current_task_dict and current_task_dict.get("category") in ("private", "practice"):
            task_bias = 5
        urge = (
            urgency * 0.45 + loneliness * 0.30 + (100 - energy) * 0.10
            + idle_hours * 0.15 + proactive_urge * 15 + task_bias
        )
        if urge > 35 and random.random() > 0.25:
            if now - last_proactive > 7200:
                return True
        return False

    # ---- Debug ----

    def debug_state(self) -> dict:
        snap = self.build_today()
        return {
            "daily_arc": {"theme": snap.theme, "tone": snap.tone, "main_goal": snap.main_goal},
            "current_task": self.current_task(),
            "generation_source": snap.generation_source,
            "today_plan": [
                {"id": t["id"], "title": t["title"], "start": t["start"], "end": t["end"],
                 "interruptible": t.get("interruptible", True), "status": t.get("status", "planned"),
                 "completion": t.get("completion", 0.0), "changed_by": t.get("changed_by", ""),
                 "change_reason": t.get("change_reason", ""), "thread_id": t.get("thread_id", ""),
                 "variation_reason": t.get("variation_reason", "")}
                for t in snap.tasks
            ],
            "triggered_events": self._triggered_events.get(snap.date, {}),
            "last_interruption": asdict(self.interruption_log[-1]) if self.interruption_log else None,
            "interruption_log": [asdict(r) for r in self.interruption_log[-3:]],
            "plan_modifications": [asdict(m) for m in self.plan_modifications[-10:]],
            "active_threads": [asdict(t) for t in self.active_threads],
            "background_thread": asdict(self.background_thread) if self.background_thread else None,
            "future_commitments": [asdict(c) for c in self.future_commitments],
            "pending_commitments": self.pending_commitments_text(),
            "recent_thread_advances": self.recent_life_history[-8:],
            "next_prepared_plan": {
                "date": self.next_day_key(),
                "ready": self.next_day_key() in self.prepared_plans,
                "generation_source": self.prepared_plans.get(self.next_day_key(), {}).get("source", ""),
            },
        }
