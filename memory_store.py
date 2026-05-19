import json
import os
import re
from datetime import datetime

from ai_client import call_ai
from config import (
    MEMORY_CONVERSATION_FILE,
    MEMORY_DELIVERY_FILE,
    MEMORY_DIR,
    MEMORY_FILE,
    MEMORY_LIFE_FILE,
    MEMORY_PROFILE_FILE,
    PERSONA_FILE,
)
from life_engine import WeatherEngine, WorldState, get_game_time, time_of_day
from memory_quality import active_profile_texts, make_memory_entry, upsert_memory_entry


def _memory_path(filename):
    return os.path.join(MEMORY_DIR, filename)


def _default_memory():
    return {
        "stats": {"stress": 50, "energy": 60},
        "summaries": [],
        "daily_memories": [],
        "user_facts": [],
        "profile_memories": [],
        "inner_goals": [],
        "pending_messages": [],
        "self_memories": [],
        "_pending_events": [],
        "life_state": {},
        "world_state": {},
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def _read_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else default
    except Exception:
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def _split_storage_exists():
    return any(
        os.path.exists(_memory_path(name))
        for name in [
            MEMORY_PROFILE_FILE,
            MEMORY_CONVERSATION_FILE,
            MEMORY_LIFE_FILE,
            MEMORY_DELIVERY_FILE,
        ]
    )


def _load_split_memory():
    memory = _default_memory()
    profile = _read_json(_memory_path(MEMORY_PROFILE_FILE), {})
    conversation = _read_json(_memory_path(MEMORY_CONVERSATION_FILE), {})
    life = _read_json(_memory_path(MEMORY_LIFE_FILE), {})
    delivery = _read_json(_memory_path(MEMORY_DELIVERY_FILE), {})

    memory.update({
        "stats": profile.get("stats", memory["stats"]),
        "user_facts": profile.get("user_facts", []),
        "profile_memories": profile.get("profile_memories", []),
        "inner_goals": profile.get("inner_goals", []),
        "summaries": conversation.get("summaries", []),
        "daily_memories": conversation.get("daily_memories", []),
        "self_memories": life.get("self_memories", []),
        "_pending_events": life.get("_pending_events", []),
        "life_state": life.get("life_state", {}),
        "world_state": life.get("world_state", {}),
        "last_diary_date": life.get("last_diary_date", ""),
        "last_event_time": life.get("last_event_time"),
        "last_interaction": life.get("last_interaction", memory["last_interaction"]),
        "pending_messages": delivery.get("pending_messages", []),
    })
    return memory


def _load_legacy_memory():
    if os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            memory = _default_memory()
            memory.update(data)
            return memory
    return _default_memory()


def _write_split_memory(memory):
    profile = {
        "stats": memory.get("stats", {"stress": 50, "energy": 60}),
        "user_facts": memory.get("user_facts", [])[-20:],
        "profile_memories": memory.get("profile_memories", [])[-120:],
        "inner_goals": memory.get("inner_goals", [])[-5:],
    }
    conversation = {
        "summaries": memory.get("summaries", [])[-100:],
        "daily_memories": memory.get("daily_memories", [])[-30:],
    }
    life = {
        "self_memories": memory.get("self_memories", [])[-90:],
        "_pending_events": memory.get("_pending_events", []),
        "life_state": memory.get("life_state", {}),
        "world_state": memory.get("world_state", {}),
        "last_diary_date": memory.get("last_diary_date", ""),
        "last_event_time": memory.get("last_event_time"),
        "last_interaction": memory.get("last_interaction", datetime.now().strftime("%Y-%m-%d %H:%M")),
    }
    delivery = {
        "pending_messages": memory.get("pending_messages", []),
    }
    _write_json(_memory_path(MEMORY_PROFILE_FILE), profile)
    _write_json(_memory_path(MEMORY_CONVERSATION_FILE), conversation)
    _write_json(_memory_path(MEMORY_LIFE_FILE), life)
    _write_json(_memory_path(MEMORY_DELIVERY_FILE), delivery)


def load_data(engine):
    persona_file = PERSONA_FILE
    with open(persona_file, 'r', encoding='utf-8') as f:
        persona = f.read()
    memory = _load_split_memory() if _split_storage_exists() else _load_legacy_memory()

    needs_save = False
    for key in ["user_facts", "profile_memories", "daily_memories", "inner_goals", "pending_messages", "self_memories", "_pending_events"]:
        if key not in memory:
            memory[key] = []
            needs_save = True
    if "life_state" not in memory:
        memory["life_state"] = {}
        needs_save = True

    # 向后兼容：旧格式 summaries（纯文本列表）→ 对象格式
    summaries = memory.get("summaries", [])
    if summaries and isinstance(summaries[0], str):
        memory["summaries"] = [
            {"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
            for s in summaries
        ]
        needs_save = True

    if memory.get("user_facts") and not memory.get("profile_memories"):
        for fact in memory.get("user_facts", []):
            entry = make_memory_entry(fact, memory_type="user_fact", source="legacy", confidence=0.78, evidence=fact)
            upsert_memory_entry(memory, entry)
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
            "profile_memories": memory.get("profile_memories", [])[-120:],
            "inner_goals": memory["inner_goals"][-5:],
            "pending_messages": memory["pending_messages"],
            "self_memories": memory["self_memories"][-90:],
            "_pending_events": memory.get("_pending_events", []),
            "life_state": memory.get("life_state", {}),
            "last_interaction": memory.get("last_interaction",
                datetime.now().strftime("%Y-%m-%d %H:%M"))
        }
        memory.update(data)
        _write_split_memory(memory)

    # 加载世界状态（向后兼容：旧 memory 无此字段自动初始化）
    world_data = memory.get("world_state", None)
    if world_data:
        engine.world = WorldState(world_data)
        engine.weather_engine = WeatherEngine(world_data)
    engine.load_life_state(memory.get("life_state", {}))
    memory["life_state"] = engine.life_state_dict()
    # 无需 else —— engine.__init__ 已用默认值初始化

    # 恢复计时器，避免重启丢失进度
    last_diary_date = ""
    saved_diary_date = memory.get("last_diary_date")
    if saved_diary_date:
        last_diary_date = saved_diary_date
    saved_event_time = memory.get("last_event_time")
    if saved_event_time:
        engine.last_event_time = saved_event_time

    memory["life_state"] = engine.life_state_dict()
    memory["world_state"] = {
        **engine.weather_engine.to_dict(),
        **engine.world.to_dict(),
    }
    _write_split_memory(memory)

    return persona, memory, last_diary_date

def save_data(ctx, stats, summaries):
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
        "daily_memories": ctx.memory.get("daily_memories", [])[-30:],
        "user_facts": ctx.memory.get("user_facts", [])[-20:],
        "profile_memories": ctx.memory.get("profile_memories", [])[-120:],
        "inner_goals": ctx.memory.get("inner_goals", [])[-5:],
        "pending_messages": ctx.memory.get("pending_messages", []),
        "self_memories": ctx.memory.get("self_memories", [])[-90:],
        "_pending_events": ctx.memory.get("_pending_events", []),
        "life_state": ctx.engine.life_state_dict(),
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "world_state": {
            **ctx.engine.weather_engine.to_dict(),
            **ctx.engine.world.to_dict(),
        },
        "last_diary_date": ctx.last_diary_date,
        "last_event_time": ctx.engine.last_event_time,
    }
    ctx.memory.update(data)
    _write_split_memory(ctx.memory)

def save_memory(ctx, reply, memory_summary):
    """用 AI 生成的摘要保存记忆（fallback 截断前40字）"""
    date_str, game_hour, _, _ = get_game_time()
    tod = time_of_day(game_hour)
    summary = memory_summary if memory_summary and memory_summary.strip() else reply[:40]
    entry_text = f"{date_str} {tod}：{summary}"
    ctx.memory["summaries"].append({
        "text": entry_text,
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    })
    save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])

def add_user_fact(ctx, fact):
    """追加用户信息，简单去重（关键词交集 > 1 视为重复）"""
    if not fact or not fact.strip():
        return
    fact = fact.strip()
    existing = ctx.memory.get("user_facts", [])
    # 提取关键词（长度为2+的连续中文字符或英文单词）
    import re as _re
    new_words = set(_re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', fact))
    for old in existing:
        old_words = set(_re.findall(r'[一-鿿]{2,}|[a-zA-Z]{3,}', old))
        if len(new_words & old_words) >= 2:
            return  # 视为重复，跳过
    existing.append(fact)
    ctx.memory["user_facts"] = existing[-20:]


def _refresh_compat_user_facts(memory):
    memory["user_facts"] = active_profile_texts(memory, "user_fact", limit=20)


def add_user_fact(ctx, fact):
    """Add a legacy user_fact through the structured memory pipeline."""
    if not fact or not fact.strip():
        return None
    entry = make_memory_entry(
        fact.strip(),
        memory_type="user_fact",
        source="chat",
        confidence=0.78,
        evidence=fact.strip(),
    )
    saved = upsert_memory_entry(ctx.memory, entry)
    _refresh_compat_user_facts(ctx.memory)
    return saved


def handle_memory_updates(ctx, updates):
    """Apply structured memory updates returned by the model."""
    if not updates or not isinstance(updates, list):
        return []

    saved_entries = []
    for item in updates:
        if not isinstance(item, dict):
            continue
        text = (item.get("text") or item.get("content") or "").strip()
        if not text:
            continue
        entry = make_memory_entry(
            text,
            memory_type=item.get("type") or "user_fact",
            source="chat",
            confidence=item.get("confidence"),
            weight=item.get("weight", item.get("importance")),
            evidence=item.get("evidence") or text,
        )
        saved = upsert_memory_entry(ctx.memory, entry)
        if saved:
            saved_entries.append(saved)

    _refresh_compat_user_facts(ctx.memory)
    return saved_entries

def handle_goal_update(ctx, goal_update):
    """解析 goal_update 字段，处理目标的增删"""
    if not goal_update or not goal_update.strip():
        return
    goals = ctx.memory.get("inner_goals", [])
    update = goal_update.strip()
    if update.startswith("add:"):
        # add:目标内容|[分类]
        content = update[4:].strip()
        nature = "私心"
        if "|[" in content:
            content, nature = content.split("|[", 1)
            nature = nature.rstrip("]")
        # 去重：同文本 || 关键词交集 ≥2
        new_words = set(re.findall(r'[一-鿿]{2,}', content))
        dup = False
        for g in goals:
            old_words = set(re.findall(r'[一-鿿]{2,}', g.get("goal", "")))
            if g["goal"] == content or len(new_words & old_words) >= 2:
                dup = True
                break
        if not dup:
            goals.append({"goal": content, "nature": nature, "since": datetime.now().strftime("%Y-%m-%d")})
    elif update.startswith("done:"):
        # done:完整目标文本
        target = update[5:].strip()
        goals = [g for g in goals if g.get("goal", "") != target]
    ctx.memory["inner_goals"] = goals[-5:]

def compress_memories(ctx):
    """当 summaries 超过 20 条，将最早那天的条目压缩为一条 daily_memory"""
    summaries = ctx.memory.get("summaries", [])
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
    daily = ctx.memory.get("daily_memories", [])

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
            ctx.memory["daily_memories"] = daily[-30:]
            # 从 summaries 中移除已压缩的条目
            ctx.memory["summaries"] = [
                s for s in summaries
                if (s["text"] if isinstance(s, dict) else s) not in to_compress
            ]
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])
    except Exception:
        pass  # 压缩失败不阻塞，下次 poll 重试

def _is_duplicate(entry_text, pending_events, hours=24):
    """检查事件是否重复：同文本 || 同关键词且24h内"""
    if not pending_events:
        return False
    now = datetime.now()
    new_words = set(re.findall(r'[一-鿿]{2,}', entry_text))
    for ev in pending_events:
        ts_str = ev.get("ts", "")
        if ts_str:
            try:
                t = datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%S")
                if (now - t).total_seconds() > hours * 3600:
                    continue
            except ValueError:
                pass
        if ev.get("text", "") == entry_text:
            return True
        old_words = set(re.findall(r'[一-鿿]{2,}', ev.get("text", "")))
        if len(new_words & old_words) >= 2:
            return True
    return False

def write_diary(ctx):
    """用 _pending_events 写今天的日记，写入 self_memories，清空缓存"""
    pending = ctx.memory.get("_pending_events", [])
    if not pending:
        return

    items = "\n".join(e["text"] for e in pending[-20:])
    weather = ctx.engine.weather_engine.current
    season = ctx.engine.calendar.get_season()
    atmos = ctx.engine.world.to_natural_language()
    mood = ctx.engine.mood

    prompt = (
        f"你是朝武芳乃，正在写今天的睡前日记。\n\n"
        f"【今天的天气】{weather} · {season} · {atmos}\n"
        f"【今天的心情底色】{mood}\n"
        f"【今天发生的事】\n{items}\n\n"
        "请用第一人称写一段40-100字的日记。要求：\n"
        "- 有情绪，不罗列清单\n"
        "- 自然地提到天气/氛围对你的影响\n"
        "- 语气是睡前写给自己看的，不用敬语\n"
        "- 只输出日记文本，不要加\"今天\"开头的标签"
    )

    msgs = [
        {"role": "system", "content": "你是朝武芳乃，在睡前写私人日记。语气自然、有情绪、不刻意总结。"},
        {"role": "user", "content": prompt}
    ]

    result = call_ai(msgs, expect_json=False, enable_thinking=False, endpoint="diary")
    if result and isinstance(result, str) and result.strip():
        today = get_game_time()[0]
        diary_entry = f"{today}：{result.strip()[:120]}"
        ctx.memory["self_memories"].append({
            "text": diary_entry,
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        })
        ctx.memory["self_memories"] = ctx.memory["self_memories"][-90:]  # 约三个月
        ctx.memory["_pending_events"] = []
        save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])

