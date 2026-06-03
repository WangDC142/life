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
    get_template,
    pick_arc,
)


# ---- Persistable State Dataclasses ----
@dataclass
class PlanModification:
    """A recorded plan change — immutable once created."""
    id: str
    created_at: str
    source: str                # "user_request" | "chat_duration" | "life_request"
    scope: str                 # "today_only"
    change_type: str           # "skip_task" | "replace_task" | "shorten_task" | "delay_task" | "note_preference"
    target_task_id: str
    applied: bool
    effect_summary: str
    request_text: str = ""
    emotional_note: str = ""
    reply_text: str = ""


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
        self.plan_modifications: list[PlanModification] = []
        self.future_commitments: list[FutureCommitment] = []
        self.interruption_log: list[InterruptionRecord] = []
        self.prepared_plans: dict = {}
        self.recent_life_history: list = []
        self.daily_planner = None
        self.planner_validation_errors: list[str] = []

        self._today_snapshot: Optional[TodaySnapshot] = None
        self._triggered_events: dict = {}  # date -> {task_id: [event_keys]}
        self._today_date = ""

    # ---- Initialization / Serialization ----

    def initialize(self, state: dict):
        """Load persisted state. Old format (no fields) -> fresh init."""
        if not isinstance(state, dict):
            state = {}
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
        self._today_snapshot = None

    def to_dict(self) -> dict:
        return {
            "recent_life_history": self.recent_life_history[-20:],
            "plan_modifications": [asdict(m) for m in self.plan_modifications],
            "future_commitments": [asdict(c) for c in self.future_commitments],
            "interruption_log": [asdict(r) for r in self.interruption_log],
            "prepared_plans": self.prepared_plans,

        }

    def get_persistable_state(self) -> dict:
        self.build_today()
        return self.to_dict()


    # ---- TodaySnapshot Building ----

    def build_today(self, force_rebuild=False,
                    is_weekend=False, school_period="通常", festival="", weather="晴") -> TodaySnapshot:
        """Build (or return cached) TodaySnapshot from template + threads + modifications."""
        today = get_game_time()[0]
        if not force_rebuild and self._today_snapshot and self._today_snapshot.date == today:
            return self._today_snapshot

        theme, tone, main_goal = pick_arc(is_weekend, school_period, festival, weather)
        tasks = None
        source = "rule_fallback"
        prepared = self.prepared_plans.get(today)
        has_prepared_non_daily = (
            not force_rebuild
            and isinstance(prepared, dict)
            and prepared.get("source") != "daily_planner"
        )
        if isinstance(prepared, dict) and prepared.get("source") == "daily_planner":
            tasks = self._tasks_from_prepared_plan(prepared, today, is_weekend, school_period)
            if tasks:
                theme = prepared.get("theme") or theme
                tone = prepared.get("tone") or tone
                main_goal = prepared.get("main_goal") or main_goal
                source = "daily_planner"

        if tasks is None and callable(self.daily_planner) and not has_prepared_non_daily:
            payload = self.planner_prompt_data(today, is_weekend, school_period, festival, weather)
            try:
                plan = self.daily_planner(payload)
            except Exception as exc:
                self.planner_validation_errors = [f"daily_planner failed: {exc}"]
                plan = None
            prepared = self.prepare_plan(today, daily_plan=plan, source="daily_planner", overwrite=True,
                                         is_weekend=is_weekend, school_period=school_period)
            if prepared.get("source") == "daily_planner":
                tasks = self._tasks_from_prepared_plan(prepared, today, is_weekend, school_period)
                if tasks:
                    theme = prepared.get("theme") or theme
                    tone = prepared.get("tone") or tone
                    main_goal = prepared.get("main_goal") or main_goal
                    source = "daily_planner"

        if tasks is None:
            slots = get_template(is_weekend, festival, school_period, weather)
            tasks = self._build_tasks_from_slots(slots)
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
            generation_source=source,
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
                "variation_reason": "",
            }
            tasks.append(t)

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
                elif "替换为" in mod.effect_summary:
                    replacement = mod.effect_summary.split("替换为", 1)[-1].strip()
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

    def _tasks_from_prepared_plan(self, plan: dict, day: str, is_weekend: bool, school_period: str) -> Optional[list]:
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        normalized, errors = self._validate_daily_plan(plan, day, is_weekend, school_period, mark_commitments=True)
        self.planner_validation_errors = errors
        return normalized if normalized and not errors else None

    def _validate_daily_plan(self, plan: dict, day: str, is_weekend: bool, school_period: str,
                             mark_commitments=False) -> tuple[Optional[list], list]:
        errors = []
        if not isinstance(plan, dict):
            return None, ["plan is not an object"]
        raw_tasks = plan.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            return None, ["tasks missing or empty"]

        normalized = []
        seen = {}
        for raw in raw_tasks:
            if not isinstance(raw, dict):
                errors.append("task is not an object")
                continue
            tid = str(raw.get("id") or "").strip()
            if not tid:
                errors.append("task id missing")
                continue
            count = seen.get(tid, 0)
            seen[tid] = count + 1
            if count:
                if tid in ("school_morning", "school_afternoon"):
                    errors.append(f"duplicate fixed school slot: {tid}")
                    continue
                tid = f"{tid}_{count + 1}"
            start = str(raw.get("start") or "").strip()
            end = str(raw.get("end") or "").strip()
            try:
                start_min = _minutes(start)
                end_min = _minutes(end)
            except Exception:
                errors.append(f"invalid time for {tid}")
                continue
            if end_min <= start_min and end != "24:00":
                errors.append(f"non-increasing time for {tid}")
                continue
            thoughts = raw.get("private_thoughts")
            if isinstance(thoughts, str):
                thoughts = [thoughts]
            if not isinstance(thoughts, list) or not thoughts:
                thoughts = ["把眼前的事情认真做好。"]
            event_pool = self._normalize_event_pool(raw.get("event_pool"), tid)
            normalized.append({
                "id": tid,
                "title": str(raw.get("title") or tid),
                "start": start,
                "end": end,
                "category": str(raw.get("category") or "private"),
                "interruptible": bool(raw.get("interruptible", True)),
                "private_thoughts": [str(x) for x in thoughts if str(x).strip()] or ["把眼前的事情认真做好。"],
                "event_pool": event_pool,
                "status": str(raw.get("status") or "planned"),
                "completion": float(raw.get("completion", 0.0) or 0.0),
                "changed_by": str(raw.get("changed_by") or ""),
                "change_reason": str(raw.get("change_reason") or ""),
                "commitment_id": str(raw.get("commitment_id") or ""),
                "variation_reason": str(raw.get("variation_reason") or raw.get("source") or ""),
                "source": str(raw.get("source") or plan.get("source") or "daily_planner"),
            })

        normalized.sort(key=lambda t: _minutes(t["start"]))
        previous_end = -1
        for task in normalized:
            start = _minutes(task["start"])
            end = _minutes(task["end"])
            if task["end"] == "24:00":
                end = 24 * 60
            if start < previous_end:
                errors.append(f"time overlap near {task['id']}")
                break
            previous_end = max(previous_end, end)

        is_school_day = (not is_weekend) and school_period != "假期"
        if is_school_day:
            fixed = {
                "school_morning": ("08:00", "12:00"),
                "school_afternoon": ("14:00", "17:00"),
            }
            by_id = {t["id"]: t for t in normalized}
            for tid, (start, end) in fixed.items():
                task = by_id.get(tid)
                if not task:
                    errors.append(f"missing fixed school slot: {tid}")
                elif task.get("start") != start or task.get("end") != end:
                    errors.append(f"fixed school slot moved: {tid}")

        ids = {t["id"] for t in normalized}
        if not any("sleep" in tid for tid in ids):
            errors.append("sleep slot missing")
        if not any(any(word in tid for word in ("breakfast", "lunch", "dinner")) for tid in ids):
            errors.append("meal slot missing")

        arranged_commitments = []
        for c in self._due_commitments(day):
            found = any(
                t.get("commitment_id") == c.id
                or c.title in t.get("title", "")
                or any(c.title in thought or c.detail in thought for thought in t.get("private_thoughts", []))
                for t in normalized
            )
            if not found:
                errors.append(f"commitment missing: {c.id}")
            else:
                arranged_commitments.append(c)

        if errors:
            return None, errors
        if mark_commitments:
            for c in arranged_commitments:
                c.fulfilled = True
        return normalized, []

    def _normalize_event_pool(self, value, task_id: str) -> list:
        if not isinstance(value, list):
            return list(EVENT_POOLS.get(task_id, []))
        pool = []
        for item in value:
            if isinstance(item, (list, tuple)) and len(item) >= 4:
                try:
                    pool.append((str(item[0]), str(item[1]), int(item[2]), float(item[3])))
                except Exception:
                    continue
            elif isinstance(item, dict):
                desc = item.get("event_desc") or item.get("desc") or item.get("title")
                prompt = item.get("ai_prompt") or item.get("prompt") or item.get("detail") or desc
                if desc:
                    try:
                        pool.append((str(desc), str(prompt), int(item.get("urgency", 48)), float(item.get("threshold", 0.5))))
                    except Exception:
                        pool.append((str(desc), str(prompt), 48, 0.5))
        return pool

    def _due_commitments(self, day: str) -> list:
        return [c for c in self.future_commitments if not c.fulfilled and c.date == day]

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

        if update_type == "note_preference":
            mod = self._add_mod("user_request", "today_only", update_type, target_id, True,
                                reason, request_text, emotional_note, reply_text)
            return mod

        if not accepted:
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 reason, request_text, emotional_note, reply_text)

        snap = self.build_today()
        task = snap.find_task(target_id)
        if not task:
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 "没有找到可调整的任务", request_text, reply_text=reply_text)
        if not self._can_change(task, update_type):
            return self._add_mod("user_request", "today_only", update_type, target_id, False,
                                 f"{task.get('title')}不能随便取消或替换", request_text, reply_text=reply_text)

        scope = "today_only"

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
                            effect, request_text, emotional_note, reply_text)
        self._today_snapshot = None   # invalidate cache
        return mod

    def _add_mod(self, source, scope, change_type, target_id, applied, effect,
                 request_text="", emotional_note="", reply_text="") -> dict:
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



    # ---- Public API: Life Requests (no hardcoded backdoor) ----

    def note_user_life_request(self, request_text="", effect="", reply_text=""):
        pass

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
            if desc in recent_texts:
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
        self.recent_life_history.append({
            "day": date,
            "step_id": task_id,
            "event": desc,
        })
        self.recent_life_history = self.recent_life_history[-20:]

    def generate_task_event(self):
        """Generate and immediately commit an event. Kept for compatibility."""
        candidate = self.peek_task_event()
        if not candidate:
            return None
        self.commit_task_event(candidate)
        return (candidate["event_desc"], candidate["ai_prompt"], candidate["urgency"])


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

        variation_text = f" 今日变化原因：{task.get('variation_reason', '')}。" if task.get("variation_reason") else ""
        changes_text = self._plan_changes_text()

        return (
            f"今日主线：{snap.theme}；情绪底色：{snap.tone}；"
            f"今天想做到的事：{snap.main_goal}。"
            f"当前任务：{task['title']}（{task.get('start', '')}-{task.get('end', '')}，进度约{int(progress * 100)}%，{interrupt_text}{status_text}）。"
            f"她此刻心里想着：{(task.get('private_thoughts') or ['把眼前的事情认真做好。'])[0]}"
            f"{variation_text}"
            f"{changes_text}"
        )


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
        return []
    def prepare_plan(self, day: str, selected_candidate_ids=None, source="rule_fallback",
                     daily_plan=None, overwrite=False, is_weekend=False, school_period="通常") -> dict:
        if day in self.prepared_plans and not overwrite:
            return self.prepared_plans[day]
        if source == "daily_planner" and isinstance(daily_plan, dict):
            tasks, errors = self._validate_daily_plan(daily_plan, day, is_weekend, school_period)
            self.planner_validation_errors = errors
            if tasks:
                plan = {
                    "date": day,
                    "source": "daily_planner",
                    "theme": daily_plan.get("theme", ""),
                    "tone": daily_plan.get("tone", ""),
                    "main_goal": daily_plan.get("main_goal", ""),
                    "planner_reason": daily_plan.get("planner_reason", daily_plan.get("reason", "")),
                    "tasks": tasks,
                    "prepared_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                }
                self.prepared_plans[day] = plan
                return plan
            source = "rule_fallback"
        elif source == "daily_planner":
            self.planner_validation_errors = ["daily_planner returned no usable plan"]
            source = "rule_fallback"

        candidates = self.preparation_candidates(day)
        selected_ids = set(selected_candidate_ids or [])
        selected = [c for c in candidates if c["id"] in selected_ids]
        if not selected:
            selected = sorted(candidates, key=lambda c: (c.get("recently_used", False), -c.get("priority", 50)))[:2]
            source = "rule_fallback"
        selected = selected[:2]

        plan = {
            "date": day,
            "source": source,
            "theme": "",
            "tone": "",
            "main_goal": "",
            "planner_reason": "rule fallback",
            "tasks": [],
            "planner_validation_errors": list(self.planner_validation_errors),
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

    def planner_prompt_data(self, day: str, is_weekend=False, school_period="通常", festival="", weather="晴",
                            engine_state=None) -> dict:
        is_school_day = (not is_weekend) and school_period != "假期"
        return {
            "day": day,
            "weather": weather,
            "engine_state": engine_state or {},
            "fixed_school_slots": [
                {"id": "school_morning", "start": "08:00", "end": "12:00"},
                {"id": "school_afternoon", "start": "14:00", "end": "17:00"},
            ] if is_school_day else [],
            "future_commitments": [asdict(c) for c in self._due_commitments(day)],
        }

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
            "daily_plan_source": snap.generation_source,
            "planner_reason": self.prepared_plans.get(snap.date, {}).get("planner_reason", ""),
            "planner_validation_errors": list(self.planner_validation_errors),
            "today_plan": [
                {"id": t["id"], "title": t["title"], "start": t["start"], "end": t["end"],
                 "interruptible": t.get("interruptible", True), "status": t.get("status", "planned"),
                 "completion": t.get("completion", 0.0), "changed_by": t.get("changed_by", ""),
                 "change_reason": t.get("change_reason", ""), "thread_id": t.get("thread_id", ""),
                 "beat_id": t.get("beat_id", ""), "commitment_id": t.get("commitment_id", ""),
                 "source": t.get("source", ""), "variation_reason": t.get("variation_reason", "")}
                for t in snap.tasks
            ],
            "triggered_events": self._triggered_events.get(snap.date, {}),
            "last_interruption": asdict(self.interruption_log[-1]) if self.interruption_log else None,
            "interruption_log": [asdict(r) for r in self.interruption_log[-3:]],
            "recent_life_history": self.recent_life_history[-20:],
            "plan_modifications": [asdict(m) for m in self.plan_modifications[-10:]],
            "future_commitments": [asdict(c) for c in self.future_commitments],
            "pending_commitments": self.pending_commitments_text(),

            "next_prepared_plan": {
                "date": self.next_day_key(),
                "ready": self.next_day_key() in self.prepared_plans,
                "generation_source": self.prepared_plans.get(self.next_day_key(), {}).get("source", ""),
            },
        }
