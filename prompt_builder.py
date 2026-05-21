import time

from life_engine import get_game_time, time_of_day
from memory_quality import active_profile_texts, profile_entries
from memory_search import conversation_text, semantic_search
from social import fetch_topic_detail, get_social_items

RECENT_CHAT_TURNS = 8
PROACTIVE_RECENT_TURNS = 5
RELATED_MEMORY_LIMIT = 6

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
    query = "\n".join([
        event_desc or "",
        ai_prompt or "",
        ctx.engine.task_context_text(),
    ])
    summaries = ctx.memory.get("summaries", [])
    recent_turns = summaries[-PROACTIVE_RECENT_TURNS:]
    older_summaries = summaries[:-PROACTIVE_RECENT_TURNS]
    daily = ctx.memory.get("daily_memories", [])
    self_entries = ctx.memory.get("self_memories", [])
    recent_text = _recent_conversation_text(recent_turns, limit=PROACTIVE_RECENT_TURNS)
    relevant = semantic_search(query, summaries=older_summaries, daily=daily, self_entries=self_entries, top_n=limit)

    lines = []
    if recent_text:
        lines.append("【刚刚的连续对话】")
        lines.append(recent_text)
    if relevant:
        lines.append("【相关记忆】")
    for item in relevant[:limit]:
        text = item.get("text", "")
        if text:
            lines.append(f"- {text}")
    return "\n".join(lines) if lines else "没有明显相关的最近对话。"


def _recent_conversation_text(entries, limit=10):
    lines = []
    for entry in entries[-limit:]:
        text = conversation_text(entry)
        if text:
            lines.append(text)
    return "\n".join(lines)


def build_system_prompt(ctx, user_query=None, image_description=None):
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    _, game_hour, _, time_str = get_game_time()
    tod = time_of_day(game_hour)

    # 最近连续对话固定进入 prompt，语义检索只补充更早的相关记忆。
    summaries = ctx.memory.get("summaries", [])
    recent_summaries = summaries[-RECENT_CHAT_TURNS:]
    older_summaries = summaries[:-RECENT_CHAT_TURNS]
    relationship_entries = active_profile_texts(ctx.memory, "relationship_progress", limit=8)
    emotional_entries = active_profile_texts(ctx.memory, "emotional_event", limit=8)
    pending_entries = [
        e for e in profile_entries(ctx.memory, status="pending", limit=8)
        if e.get("type") in ("user_fact", "preference", "uncertain")
    ]
    relationship_text = "\n".join(f"- {t}" for t in relationship_entries) if relationship_entries else "（还没有明确的关系进展）"
    emotional_text = "\n".join(f"- {t}" for t in emotional_entries) if emotional_entries else "（暂时没有需要特别记住的情绪事件）"
    pending_text = "\n".join(
        f"- {e.get('text')}（置信度 {e.get('confidence', 0):.2f}，不要当成确定事实）"
        for e in pending_entries
    ) if pending_entries else "（没有待确认的信息）"
    daily = ctx.memory.get("daily_memories", [])
    self_entries = ctx.memory.get("self_memories", [])
    recent_chat_text = _recent_conversation_text(recent_summaries, limit=RECENT_CHAT_TURNS)
    if user_query and (older_summaries or daily or self_entries):
        relevant = semantic_search(user_query, summaries=older_summaries, daily=daily, self_entries=self_entries, top_n=RELATED_MEMORY_LIMIT)
        related_memory_text = "\n".join(r["text"] for r in relevant) if relevant else "（没有检索到额外相关记忆）"
    else:
        related_memory_text = "（没有额外相关记忆）"

    # 自我记忆（最近的生活片段，不参与语义检索时直接取最近 5 条）
    recent_self = self_entries[-5:]
    self_text = "\n".join(e["text"] for e in recent_self) if recent_self else "（今天还没有特别的事）"
    facts = active_profile_texts(ctx.memory, "user_fact", limit=20) or ctx.memory.get("user_facts", [])
    facts_text = "\n".join(f"- {f}" for f in facts[-20:]) if facts else "（你还不太了解将臣大人的事）"
    daily_text = daily[-1]["text"] if (daily and not user_query) else "（长期记忆按相关性检索，不常驻展开）"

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
【关于将臣大人，你所知道的】:
{facts_text}
【关系进展】
{relationship_text}
【需要记住的情绪事件】
{emotional_text}
【待确认的信息（不要当成确定事实）】
{pending_text}
【记忆写入规则】默认不要写 memory_updates，除非这轮里将臣大人明确说出了稳定、长期、以后还应该记得的信息。普通关心、普通调情、芳乃自己的心情、一次性天气/课程/日常状态、你对关系的推断都不要写入。需要写时最多一条，只能写 user_fact、preference 或 relationship_progress；必须有来自将臣大人原话的依据。不要写 emotional_event，不要把芳乃自己的想象或误会写成画像记忆。
【心中在意的事】:
{goals_text}
【自己今天的生活】:
{self_text}
【刚刚的连续对话】
{recent_chat_text if recent_chat_text else "（刚刚还没有连续对话）"}
【相关记忆】
{related_memory_text}
【过往的日子】
{daily_text}
【刚才刷到的热搜和话题】:
{social_text}
{image_section}【此刻】: {get_game_time()[0]} {tod} {time_str} · {_atmosphere_text(ctx.engine)} · 距上次对话：{gap_text}
【正在经历的生活】: {ctx.engine.task_context_text()}
【状态】: 心情 {ctx.engine.mood}({ctx.engine.mood_counter}) · 压力 {ctx.engine.stress} · 精力 {ctx.engine.energy} · 寂寞感 {ctx.engine.loneliness}
【本轮表达校准】
自然接话，优先推进当前话题。不要反复说“请忘掉/当作没听到/我什么都没说/真是不知廉耻”，不要靠自我否定表现害羞；如果将臣大人在表达亲近、想念或一起做某件事的愿望，要把这份亲近接住，可以害羞、嘴硬，但要流露一点期待和依赖。
【计划变更规则】
如果将臣大人明确要求你改变今天的生活安排，而你在回复里答应、折中或拒绝，请在 JSON 中额外包含 plan_update 字段。
plan_update 格式：{{"type":"none|skip_task|shorten_task|delay_task|replace_task|note_preference","accepted":true/false,"target_task_id":"任务id或current","replacement_title":"可选","reason":"原因","emotional_note":"你的心情"}}
如果没有计划变更，plan_update 必须是 {{"type":"none","accepted":false}}。
不要口头答应一件会改变今天安排的事却不给出 plan_update；如果是上课、考试、睡眠等不能随便取消的事，请 accepted=false 或给出折中方案。
"""
