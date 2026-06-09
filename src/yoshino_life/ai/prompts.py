import json
import time
from datetime import datetime

from src.yoshino_life.config import (
    VECTOR_MEMORY_MAX_ITEM_CHARS,
    VECTOR_MEMORY_MAX_PROMPT_CHARS,
    VECTOR_MEMORY_MAX_RESULTS,
    VECTOR_MEMORY_MIN_SCORE,
)
from src.yoshino_life.life.engine import get_game_time, time_of_day
from src.yoshino_life.memory.search import conversation_text
from src.yoshino_life.social.topics import fetch_topic_detail, get_social_items

RECENT_CHAT_TURNS = 12
RECENT_CHAT_WINDOW_MINUTES = None
PROACTIVE_RECENT_TURNS = 5
PROACTIVE_JUDGE_RECENT_TURNS = 3
PROACTIVE_JUDGE_VECTOR_RESULTS = 3
PROACTIVE_JUDGE_VECTOR_CHARS = 500


def _vector_memory_section(ctx, query, recent_turns):
    service = getattr(ctx, "vector_memory", None)
    if not service or not query or not query.strip():
        return ""
    recent_ids = {
        entry.get("id")
        for entry in recent_turns
        if isinstance(entry, dict) and entry.get("id")
    }
    results = service.query(query, limit=VECTOR_MEMORY_MAX_RESULTS * 3)
    labels = {
        ("chat", "user"): "将臣原话",
        ("chat", "assistant"): "芳乃旧话",
        ("daily", ""): "每日记录",
        ("self", ""): "芳乃生活",
    }
    reminder = "提示：旧记录需区分说话主体；若与将臣大人本轮说法冲突，以本轮为准。"
    lines = ["【与本轮话题有关的旧记忆】", reminder]
    used_text = set()
    used_turns = set()
    used_chars = sum(len(line) + 1 for line in lines)
    count = 0
    for item in results:
        if float(item.get("rerank_score", 0)) < VECTOR_MEMORY_MIN_SCORE:
            continue
        turn_id = item.get("turn_id", "")
        if turn_id and (turn_id in recent_ids or turn_id in used_turns):
            continue
        text = (item.get("text") or "").strip().replace("\n", " / ")
        if not text or text in used_text:
            continue
        text = text[:VECTOR_MEMORY_MAX_ITEM_CHARS]
        key = (item.get("source", ""), item.get("speaker", ""))
        if item.get("source") == "profile":
            label = "关系记忆" if item.get("retrieval_role") == "relationship" else "关于将臣"
        else:
            label = labels.get(key) or labels.get((key[0], "")) or "旧记忆"
        line = f"- [{label}] {text}"
        if used_chars + len(line) + 1 > VECTOR_MEMORY_MAX_PROMPT_CHARS:
            break
        lines.append(line)
        used_chars += len(line) + 1
        used_text.add(text)
        if turn_id:
            used_turns.add(turn_id)
        count += 1
        if count >= VECTOR_MEMORY_MAX_RESULTS:
            break
    return "\n".join(lines) if count else ""


def _proactive_judge_vector_memory_section(ctx, query, recent_turns):
    service = getattr(ctx, "vector_memory", None)
    if not service or not query or not query.strip():
        return ""
    recent_ids = {
        entry.get("id")
        for entry in recent_turns
        if isinstance(entry, dict) and entry.get("id")
    }
    labels = {
        ("chat", "user"): "将臣原话",
        ("chat", "assistant"): "芳乃旧话",
        ("daily", ""): "每日记录",
        ("self", ""): "芳乃生活",
    }
    preferred = []
    fallback_assistant = []
    used_text = set()
    for item in service.query(query, limit=PROACTIVE_JUDGE_VECTOR_RESULTS * 4):
        if float(item.get("rerank_score", 0)) < VECTOR_MEMORY_MIN_SCORE:
            continue
        turn_id = item.get("turn_id", "")
        if turn_id and turn_id in recent_ids:
            continue
        text = (item.get("text") or "").strip().replace("\n", " / ")
        if not text or text in used_text:
            continue
        used_text.add(text)
        key = (item.get("source", ""), item.get("speaker", ""))
        if item.get("source") == "profile":
            label = "关系记忆" if item.get("retrieval_role") == "relationship" else "关于将臣"
        else:
            label = labels.get(key) or labels.get((key[0], "")) or "旧记忆"
        line = f"- [{label}] {text[:VECTOR_MEMORY_MAX_ITEM_CHARS]}"
        if item.get("source") == "chat" and item.get("speaker") == "assistant":
            fallback_assistant.append(line)
        else:
            preferred.append(line)

    selected = preferred[:PROACTIVE_JUDGE_VECTOR_RESULTS]
    if len(selected) < PROACTIVE_JUDGE_VECTOR_RESULTS:
        selected.extend(fallback_assistant[:PROACTIVE_JUDGE_VECTOR_RESULTS - len(selected)])
    if not selected:
        return ""

    lines = ["【判断相关旧记忆】"]
    used_chars = sum(len(line) + 1 for line in lines)
    kept = 0
    for line in selected:
        if used_chars + len(line) + 1 > PROACTIVE_JUDGE_VECTOR_CHARS:
            break
        lines.append(line)
        used_chars += len(line) + 1
        kept += 1
    return "\n".join(lines) if kept else ""


def _proactive_judge_task_summary(ctx):
    task = ctx.engine.current_task or {}
    if not task:
        return "当前时段：未知"
    title = task.get("title", "") or ctx.engine.activity
    original = task.get("original_title", "")
    status = task.get("status", "active")
    start = task.get("start", "")
    end = task.get("end", "")
    interrupt = "可回消息" if task.get("interruptible", True) else "不方便打断"
    reason = task.get("change_reason", "")
    if status == "free" and original:
        base = f"当前时段：{title}（原为{original}，已跳过，{interrupt}）"
    elif status in ("skipped", "delayed", "compressed", "replaced"):
        base = f"当前时段：{title}（{status}，{interrupt}）"
    else:
        base = f"当前时段：{title}（{start}-{end}，{interrupt}）"
    return base + (f"；变化：{reason}" if reason else "")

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


def build_proactive_context(ctx, event_desc, ai_prompt, limit=5):
    """Build read-only context for proactive messages."""
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    turns = ctx.memory.get("turns", [])
    recent_turns, _ = _split_recent_continuous_turns(turns, limit=PROACTIVE_JUDGE_RECENT_TURNS)
    recent_text = _recent_conversation_text(recent_turns, limit=PROACTIVE_JUDGE_RECENT_TURNS)
    task_title = (ctx.engine.current_task or {}).get("title", "") or ctx.engine.activity
    query = "\n".join(part for part in (event_desc, ai_prompt, task_title) if part)
    vector_text = _vector_memory_section(ctx, query, recent_turns)

    lines = []
    if recent_text:
        lines.append("【刚刚的连续对话】")
        lines.append(recent_text)
    if vector_text:
        lines.append(vector_text)
    return "\n".join(lines) if lines else "没有明显相关的最近对话。"


def build_proactive_judge_prompt(ctx, candidate_event=None):
    """Build a focused prompt for deciding whether Yoshino should proactively message."""
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    game_day, game_hour, _, time_str = get_game_time()
    tod = time_of_day(game_hour)
    turns = ctx.memory.get("turns", [])
    recent_turns, _ = _split_recent_continuous_turns(turns, limit=PROACTIVE_JUDGE_RECENT_TURNS)
    recent_text = _recent_conversation_text(recent_turns, limit=PROACTIVE_JUDGE_RECENT_TURNS)
    candidate_event = candidate_event or {}
    candidate_desc = candidate_event.get("event_desc", "")
    candidate_prompt = candidate_event.get("ai_prompt", "")
    candidate_urgency = candidate_event.get("urgency", 0)
    task = ctx.engine.current_task or {}
    task_title = task.get("title", "") or ctx.engine.activity
    vector_query = "\n".join(part for part in (candidate_desc, candidate_prompt, task_title, recent_text) if part)
    vector_text = _proactive_judge_vector_memory_section(ctx, vector_query, recent_turns)

    now = time.time()
    contact_gap_minutes = int((now - ctx.engine.last_contact) / 60) if ctx.engine.last_contact else 9999
    proactive_gap_minutes = int((now - ctx.engine.last_proactive) / 60) if ctx.engine.last_proactive else 9999
    pending_count = len(ctx.memory.get("pending_messages", []))
    image_jobs = [
        job for job in ctx.memory.get("image_jobs", [])
        if isinstance(job, dict) and job.get("status") in {"submitted", "queued", "running"}
    ]

    return f"""你是芳乃主动消息系统中的独立判断 AI。你不扮演芳乃，也不写给用户的消息。
你的唯一任务是判断：此刻芳乃是否应该主动找将臣大人说话。

## 判断原则
- 可以在没有候选生活事件时主动开口，但必须有自然理由：想念、刚才话题余韵、空下来的时间、安静天气里想分享一点生活。
- 不要为了刷存在感而开口；刚聊过、刚主动发过、当前任务不方便打断、休息时间，应更克制。
- 当前时段和计划变更很重要：如果当前原本该忙但空下来了，可以影响是否开口。
- 如果选择开口，只给一个清晰意图，不要把多个话题塞在一起。
- 如果候选事件只是系统检测到但不值得说，可以 should_message=false。

## 当前状态
时间：{game_day} {tod} {time_str}
环境：{_atmosphere_text(ctx.engine)}
{_proactive_judge_task_summary(ctx)}
心情：{ctx.engine.mood}；压力：{ctx.engine.stress}；精力：{ctx.engine.energy}；寂寞感：{ctx.engine.loneliness}
距上次互动：{contact_gap_minutes}分钟；距上次主动消息：{proactive_gap_minutes}分钟
待投递消息数：{pending_count}；进行中图片任务数：{len(image_jobs)}

## 候选生活事件
类型：{candidate_event.get("kind", "none")}
事件：{candidate_desc or "（无）"}
事件提示：{candidate_prompt or "（无）"}
事件紧迫度：{candidate_urgency}

## 最近连续对话
{recent_text if recent_text else "（刚刚没有连续对话）"}

{vector_text if vector_text else "（没有明显相关旧记忆）"}

严格输出 JSON：
{{"should_message":false,"reason_type":"life_event|miss_user|follow_up|quiet_share|none","event_desc":"","message_intent":"","urgency":0,"cooldown_minutes":20,"allow_image_judge":false,"reason":""}}"""


def build_daily_planner_prompt(ctx, payload):
    """Build the daily planner prompt. It must not call build_today()."""
    payload = payload or {}
    commitments = payload.get("future_commitments", []) or []
    fixed_school = payload.get("fixed_school_slots", []) or []
    engine_state = payload.get("engine_state", {}) or {}

    mood = engine_state.get("mood", "")
    stress = engine_state.get("stress", 0)
    energy = engine_state.get("energy", 0)

    school_section = ""
    if fixed_school:
        school_section = (
            "\n上学日，以下时段必须原样保留（id/start/end 不可改）："
            + json.dumps(fixed_school, ensure_ascii=False)
        )

    commitment_section = ""
    if commitments:
        slim = [
            {"title": c.get("title"), "detail": c.get("detail")}
            for c in commitments[:3]
        ]
        commitment_section = (
            "\n\n今天必须兑现的约定，要安排进对应时段：\n"
            + json.dumps(slim, ensure_ascii=False)
        )

    return f"""你是芳乃的日程编排 AI，负责为她拟定一天的真实生活日程。

日期：{payload.get('day')}　天气：{payload.get('weather')}　心情：{mood}　压力：{stress}　精力：{energy}{school_section}{commitment_section}

【任务要求】
- 从 00:00 到 24:00 排满全天，时段连续不重叠
- 必须包含两段睡眠（00:00-05:50左右、22:30-24:00左右）和早中晚三餐
- 学校时段严格按上述 id/start/end 原样保留
- 其余时段根据天气、心情自由发挥，任务名要具体有生活感
- 严格只输出标准 JSON 字符串，不要任何多余解释、不要 markdown

{{
  "theme": "今日主题",
  "tone": "情绪底色",
  "main_goal": "今天想做到的事",
  "planner_reason": "简短理由",
  "tasks": [
    {{
      "id": "唯一id",
      "title": "任务名",
      "start": "HH:MM",
      "end": "HH:MM",
      "category": "rest|home|school|commute|shrine|practice|study|private|free",
      "interruptible": true
    }}
  ]
}}"""


def _entry_time_label(entry):
    if not isinstance(entry, dict):
        return ""
    ts = entry.get("ts", "")
    if not ts:
        return ""
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S").strftime("%H:%M")
    except ValueError:
        return ts


def _recent_conversation_text(entries, limit=10):
    lines = []
    for entry in entries[-limit:]:
        text = conversation_text(entry)
        if text:
            time_label = _entry_time_label(entry)
            lines.append(f"[{time_label}] {text}" if time_label else text)
    return "\n".join(lines)


def _split_recent_continuous_turns(entries, now=None, limit=RECENT_CHAT_TURNS, window_minutes=RECENT_CHAT_WINDOW_MINUTES):
    """Only same-day turns count as continuous conversation."""
    now = now or datetime.now()
    recent = []
    recent_indexes = set()
    cutoff_seconds = window_minutes * 60 if window_minutes else None
    for idx in range(len(entries) - 1, -1, -1):
        entry = entries[idx]
        if not isinstance(entry, dict):
            continue
        ts = entry.get("ts")
        if not ts:
            continue
        try:
            entry_time = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
        age_seconds = (now - entry_time).total_seconds()
        if entry_time.date() != now.date() or age_seconds < 0:
            continue
        if cutoff_seconds is not None and age_seconds > cutoff_seconds:
            continue
        recent.append(entry)
        recent_indexes.add(idx)
        if len(recent) >= limit:
            break
    recent.reverse()
    older = [entry for idx, entry in enumerate(entries) if idx not in recent_indexes]
    return recent, older


def build_system_prompt(ctx, user_query=None, image_description=None):
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    _, game_hour, _, time_str = get_game_time()
    tod = time_of_day(game_hour)

    # Same-day turns are treated as continuous conversation, even if there was a long gap.
    turns = ctx.memory.get("turns", [])
    recent_turns, _ = _split_recent_continuous_turns(turns)
    recent_chat_text = _recent_conversation_text(recent_turns, limit=RECENT_CHAT_TURNS)
    vector_query = (user_query or "").strip() or (image_description or "").strip()
    vector_text = _vector_memory_section(ctx, vector_query, recent_turns)
    vector_section = f"{vector_text}\n" if vector_text else ""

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
    gap_minutes = (time.time() - ctx.engine.last_contact) / 60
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

    goals = ctx.memory.get("inner_goals", [])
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

    return f"""{ctx.persona}
【心中在意的事】:
{goals_text}
【刚刚的连续对话】
{recent_chat_text if recent_chat_text else "（刚刚还没有连续对话）"}
{vector_section}【刚才刷到的热搜和话题】:
{social_text}
{image_section}【此刻】: {get_game_time()[0]} {tod} {time_str} · {_atmosphere_text(ctx.engine)} · 距上次对话：{gap_text}
【正在经历的生活】: {ctx.engine.task_context_text()}
【状态】: 心情 {ctx.engine.mood}({ctx.engine.mood_counter}) · 压力 {ctx.engine.stress} · 精力 {ctx.engine.energy} · 寂寞感 {ctx.engine.loneliness}
"""


def build_plan_judge_prompt(ctx, user_msg, yoshino_reply):
    """Build a focused prompt for the plan judge AI — no persona, just schedule + rules."""
    schedule = ctx.engine.today_schedule_text()
    commitments = ctx.engine.pending_commitments_text()

    return f"""你是芳乃的计划判断助手。你的任务是：根据用户说的话和芳乃回复的内容，判断今天计划变更、管理未来约定。

## 今日任务表（task_id | 任务名 | 时间段 | 可调整性）

{schedule}

## 当前待履行的未来约定
{commitments}

## 用户说的话
{user_msg}

## 芳乃的回复
{yoshino_reply}

## 判断规则 — 今日计划变更

1. 如果用户没有要求改变今天计划，输出 type=none。
2. 如果芳乃在回复中明确拒绝，accepted 必须是 false。
3. 你只负责输出“想怎么改”，不要重写整天日程；后端会验证冲突并重排局部时间线。
4. 学校固定时段 school_morning、school_afternoon 和 sleep 系列任务不可改、不可删、不可覆盖。
5. rest 类任务不可删除，只能在必要时被后端压缩。
6. target / target_task_id 必须从上方任务表中选择实际存在的 id；add 可以不填 target。
7. 如果只是“今天别学了/跳过这个”输出 skip；“稍微缩短”输出 shorten；“晚点做”输出 delay；“改成另一件事”输出 replace。
8. 如果用户明确给出时间段，优先输出 add 或 resize，并在 change_detail 里写清 start/end 或 new_start/new_end。

可输出的今日变更类型：
- add：新增任务，必须有 change_detail.title/start/end/category。
- remove：删除一个可调整任务，必须有 target_task_id。
- replace：替换任务内容，必须有 target_task_id 和 change_detail.title/category。
- resize：修改任务时间，必须有 target_task_id 和 change_detail.new_start/new_end。
- swap：交换两个任务时间，必须有 change_detail.task_a/task_b。
- skip / shorten / delay：兼容轻量标签行为，必须有 target_task_id。
- none：没有今日计划变更。

## 判断规则 — 未来约定管理

7. future_commitment：如果用户和芳乃约定了未来某天要做的事（明天/后天/下周等），且芳乃回复中接受了，填写此字段。
   date 必须是 MM月DD日 格式。slot_hint 优先从上方任务表选择 task_id，无法判断时用 "flexible"。
   如果需要改期，输出 cancel_future_commitment 取消旧约定 + future_commitment 创建新约定。
8. cancel_future_commitment：如果双方同意取消已有约定，填写要取消的 date 和 slot_hint。
   没有未来约定操作时，两个字段都为 null。

输出严格 JSON：
{{"type":"none|add|remove|replace|resize|swap|skip|shorten|delay|note_preference","accepted":true|false,"target_task_id":"任务id或空","change_detail":{{}},"reason":"","emotional_note":"","future_commitment":null,"cancel_future_commitment":null}}
change_detail 示例：
add: {{"title":"休息一下","start":"15:30","end":"16:00","category":"rest"}}
replace: {{"title":"看恋爱小说","category":"private"}}
resize: {{"new_start":"17:00","new_end":"18:30"}}
swap: {{"task_a":"practice","task_b":"shrine_duty"}}
future_commitment 非 null 格式：{{"date":"MM月DD日","slot_hint":"任务id或flexible","title":"约定内容","detail":"上下文"}}
cancel_future_commitment 非 null 格式：{{"date":"MM月DD日","slot_hint":"任务id"}}"""
