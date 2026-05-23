import time
from datetime import datetime

from life_engine import get_game_time, time_of_day
from memory_search import conversation_text
from social import fetch_topic_detail, get_social_items

RECENT_CHAT_TURNS = 12
RECENT_CHAT_WINDOW_MINUTES = 60
PROACTIVE_RECENT_TURNS = 5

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
    summaries = ctx.memory.get("summaries", [])
    recent_turns, _ = _split_recent_continuous_turns(summaries, limit=PROACTIVE_RECENT_TURNS)
    recent_text = _recent_conversation_text(recent_turns, limit=PROACTIVE_RECENT_TURNS)

    lines = []
    if recent_text:
        lines.append("【刚刚的连续对话】")
        lines.append(recent_text)
    return "\n".join(lines) if lines else "没有明显相关的最近对话。"


def _recent_conversation_text(entries, limit=10):
    lines = []
    for entry in entries[-limit:]:
        text = conversation_text(entry)
        if text:
            lines.append(text)
    return "\n".join(lines)


def _split_recent_continuous_turns(entries, now=None, limit=RECENT_CHAT_TURNS, window_minutes=RECENT_CHAT_WINDOW_MINUTES):
    """Only same-day turns inside a short window count as continuous conversation."""
    now = now or datetime.now()
    recent = []
    recent_indexes = set()
    cutoff_seconds = window_minutes * 60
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
        if entry_time.date() != now.date() or age_seconds < 0 or age_seconds > cutoff_seconds:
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

    # Only truly recent same-day turns are treated as "continuous conversation".
    summaries = ctx.memory.get("summaries", [])
    recent_summaries, _ = _split_recent_continuous_turns(summaries)
    recent_chat_text = _recent_conversation_text(recent_summaries, limit=RECENT_CHAT_TURNS)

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
【刚才刷到的热搜和话题】:
{social_text}
{image_section}【此刻】: {get_game_time()[0]} {tod} {time_str} · {_atmosphere_text(ctx.engine)} · 距上次对话：{gap_text}
【正在经历的生活】: {ctx.engine.task_context_text()}
【状态】: 心情 {ctx.engine.mood}({ctx.engine.mood_counter}) · 压力 {ctx.engine.stress} · 精力 {ctx.engine.energy} · 寂寞感 {ctx.engine.loneliness}
"""
