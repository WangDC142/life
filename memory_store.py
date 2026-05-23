import json
import os
import re
import uuid
from datetime import datetime, timedelta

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
from memory_search import conversation_text
from memory_quality import active_profile_texts, make_memory_entry, upsert_memory_entry

SUMMARY_LIMIT = 150
DAILY_MEMORY_LIMIT = 30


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
        "image_jobs": [],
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


def _split_storage_mtime():
    mtimes = [
        os.path.getmtime(_memory_path(name))
        for name in [
            MEMORY_PROFILE_FILE,
            MEMORY_CONVERSATION_FILE,
            MEMORY_LIFE_FILE,
            MEMORY_DELIVERY_FILE,
        ]
        if os.path.exists(_memory_path(name))
    ]
    return max(mtimes) if mtimes else 0


def _legacy_memory_is_newer():
    return os.path.exists(MEMORY_FILE) and os.path.getmtime(MEMORY_FILE) > _split_storage_mtime()


def _merge_unique_text_entries(current, incoming):
    seen = set()
    merged = []
    for item in list(current or []) + list(incoming or []):
        text = conversation_text(item)
        if not text or text in seen:
            continue
        seen.add(text)
        merged.append(item if isinstance(item, dict) else {"text": text, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
    return merged


def _merge_daily_memories(current, incoming):
    merged = {}
    ordered = []
    for item in list(current or []) + list(incoming or []):
        if not isinstance(item, dict):
            continue
        key = item.get("day") or item.get("text")
        if not key:
            continue
        if key not in merged:
            ordered.append(key)
        merged[key] = item
    return [merged[key] for key in ordered]


def _merge_goals(current, incoming):
    merged = []
    seen = set()
    for goal in list(current or []) + list(incoming or []):
        if not isinstance(goal, dict):
            continue
        key = goal.get("goal")
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(goal)
    return merged


def _merge_legacy_memory(memory):
    legacy = _load_legacy_memory()
    memory["stats"] = legacy.get("stats", memory.get("stats", {"stress": 50, "energy": 60}))
    memory["summaries"] = _merge_unique_text_entries(memory.get("summaries", []), legacy.get("summaries", []))[-SUMMARY_LIMIT:]
    memory["daily_memories"] = _merge_daily_memories(memory.get("daily_memories", []), legacy.get("daily_memories", []))[-DAILY_MEMORY_LIMIT:]
    memory["self_memories"] = _merge_unique_text_entries(memory.get("self_memories", []), legacy.get("self_memories", []))[-90:]
    memory["_pending_events"] = _merge_unique_text_entries(memory.get("_pending_events", []), legacy.get("_pending_events", []))
    memory["inner_goals"] = _merge_goals(memory.get("inner_goals", []), legacy.get("inner_goals", []))[-5:]
    memory["pending_messages"] = legacy.get("pending_messages", memory.get("pending_messages", []))
    memory["last_interaction"] = legacy.get("last_interaction", memory.get("last_interaction", datetime.now().strftime("%Y-%m-%d %H:%M")))
    if legacy.get("world_state"):
        memory["world_state"] = legacy["world_state"]
    if legacy.get("last_diary_date"):
        memory["last_diary_date"] = legacy["last_diary_date"]
    if legacy.get("last_event_time"):
        memory["last_event_time"] = legacy["last_event_time"]
    for fact in legacy.get("user_facts", []):
        entry = make_memory_entry(fact, memory_type="user_fact", source="legacy", confidence=0.78, evidence=fact)
        upsert_memory_entry(memory, entry)
    memory["user_facts"] = active_profile_texts(memory, "user_fact", limit=20)
    return memory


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
        "image_jobs": delivery.get("image_jobs", []),
    })
    if _legacy_memory_is_newer():
        memory = _merge_legacy_memory(memory)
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
        "summaries": memory.get("summaries", [])[-SUMMARY_LIMIT:],
        "daily_memories": memory.get("daily_memories", [])[-DAILY_MEMORY_LIMIT:],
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
        "image_jobs": memory.get("image_jobs", []),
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
    for key in ["user_facts", "profile_memories", "daily_memories", "inner_goals", "pending_messages", "image_jobs", "self_memories", "_pending_events"]:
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
    if len(memory.get("summaries", [])) > SUMMARY_LIMIT:
        memory["summaries"] = memory["summaries"][-SUMMARY_LIMIT:]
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
        for s in memory["summaries"][-SUMMARY_LIMIT:]:
            if isinstance(s, str):
                cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
            else:
                cleaned.append(s)
        data = {
            "stats": memory.get("stats", {"stress": 50, "energy": 60}),
            "summaries": cleaned,
            "daily_memories": memory["daily_memories"][-DAILY_MEMORY_LIMIT:],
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
    for s in summaries[-SUMMARY_LIMIT:]:
        if isinstance(s, str):
            cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
        else:
            cleaned.append(s)
    data = {
        "stats": stats,
        "summaries": cleaned,
        "daily_memories": ctx.memory.get("daily_memories", [])[-DAILY_MEMORY_LIMIT:],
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

def save_memory(
    ctx,
    user_text,
    assistant_text,
    assistant_image="",
    assistant_media_type="image",
    image_caption="",
    image_status="",
    image_job_id="",
):
    """Save one raw conversation turn for readable history and retrieval."""
    turn = {
        "id": f"turn_{uuid.uuid4().hex[:12]}",
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "user": (user_text or "").strip(),
        "assistant": (assistant_text or "").strip(),
    }
    if assistant_image:
        turn["image"] = assistant_image
        turn["media_type"] = assistant_media_type or "image"
    if image_caption:
        turn["image_caption"] = image_caption
    elif assistant_image:
        turn["image_caption"] = "发送了一张照片"
    if image_status:
        turn["image_status"] = image_status
    if image_job_id:
        turn["image_job_id"] = image_job_id
    ctx.memory["summaries"].append(turn)
    ctx.memory["summaries"] = ctx.memory["summaries"][-SUMMARY_LIMIT:]
    return turn["id"]


def update_turn_image(ctx, turn_id, *, image="", media_type="image", image_caption="", image_status="", image_job_id=""):
    if not turn_id:
        return False
    for turn in ctx.memory.get("summaries", []):
        if not isinstance(turn, dict) or turn.get("id") != turn_id:
            continue
        if image:
            turn["image"] = image
            turn["media_type"] = media_type or "image"
        if image_caption:
            turn["image_caption"] = image_caption
        if image_status:
            turn["image_status"] = image_status
        if image_job_id:
            turn["image_job_id"] = image_job_id
        return True
    return False


def _summary_day_key(entry):
    if isinstance(entry, dict) and entry.get("ts"):
        try:
            t = datetime.strptime(entry["ts"], "%Y-%m-%dT%H:%M:%S")
            return _day_label(t)
        except ValueError:
            pass
    text = conversation_text(entry)
    m = re.match(r'(\d{1,2}月\d{1,2}日)', text)
    return m.group(1) if m else ""


def _day_label(dt):
    return dt.strftime("%m月%d日")


def _summary_texts_for_day(summaries, day_key):
    texts = []
    for entry in summaries:
        if _summary_day_key(entry) != day_key:
            continue
        text = conversation_text(entry)
        if text:
            texts.append(text)
    return texts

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


PROFILE_USER_FACT_MARKERS = [
    "我喜欢", "我讨厌", "我不喜欢", "我习惯", "我是", "我在", "我有",
    "我没有", "我的", "我会", "我要", "我想", "我希望", "我最近",
    "喜欢", "讨厌", "不喜欢", "习惯", "经常", "一直", "以后", "下次", "工作", "北京",
]

PROFILE_RELATIONSHIP_MARKERS = [
    "约定", "答应", "承诺", "等着我", "一起", "第一个", "以后",
    "下次", "陪你", "依靠", "恋人", "喜欢你", "想你",
]

PROFILE_MEMORY_ALLOWED_TYPES = {"user_fact", "preference", "relationship_progress"}
PROFILE_MEMORY_TYPE_WEIGHT = {
    "user_fact": 0.9,
    "preference": 1.0,
    "relationship_progress": 1.1,
}


def _profile_chars(text):
    chars = set(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text or ""))
    return chars - set("我你他她它的是了啊呢吧吗呀将臣大人芳乃这个那个一下")


def _profile_grounded_in_user_text(text, evidence, user_text):
    if not user_text or not user_text.strip():
        return False
    claim_chars = _profile_chars(f"{text}{evidence}")
    user_chars = _profile_chars(user_text)
    if not claim_chars or not user_chars:
        return False
    overlap = len(claim_chars & user_chars)
    return overlap >= max(3, min(6, len(claim_chars) // 3))


def _profile_has_marker(text, markers):
    return any(marker in (text or "") for marker in markers)


def _profile_update_is_significant(memory_type, text, evidence, user_text, confidence):
    if memory_type not in PROFILE_MEMORY_ALLOWED_TYPES:
        return False
    if confidence is not None:
        try:
            if float(confidence) < 0.72:
                return False
        except (TypeError, ValueError):
            return False
    if len(text) < 6 or len(text) > 80:
        return False
    if not _profile_grounded_in_user_text(text, evidence, user_text):
        return False

    source = f"{user_text}\n{text}\n{evidence}"
    if memory_type in ("user_fact", "preference"):
        return _profile_has_marker(source, PROFILE_USER_FACT_MARKERS)
    if memory_type == "relationship_progress":
        return _profile_has_marker(source, PROFILE_RELATIONSHIP_MARKERS)
    return False


def add_user_fact(ctx, fact, user_text=""):
    """Add a legacy user_fact through the structured memory pipeline."""
    if not fact or not fact.strip():
        return None
    if not _profile_update_is_significant("user_fact", fact.strip(), fact.strip(), user_text, 0.78):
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


def handle_memory_updates(ctx, updates, user_text="", assistant_text=""):
    """Apply structured memory updates returned by the model."""
    if not updates or not isinstance(updates, list):
        return []

    candidates = []
    for index, item in enumerate(updates):
        if not isinstance(item, dict):
            continue
        text = (item.get("text") or item.get("content") or "").strip()
        if not text:
            continue
        memory_type = item.get("type") or "user_fact"
        evidence = (item.get("evidence") or "").strip()
        confidence = item.get("confidence")
        if not _profile_update_is_significant(memory_type, text, evidence, user_text, confidence):
            continue
        try:
            conf_score = float(confidence) if confidence is not None else 0.75
        except (TypeError, ValueError):
            conf_score = 0.75
        try:
            importance = float(item.get("weight", item.get("importance", 0.6)))
        except (TypeError, ValueError):
            importance = 0.6
        score = (conf_score * 0.55) + (importance * 0.35) + PROFILE_MEMORY_TYPE_WEIGHT.get(memory_type, 0.7)
        candidates.append((score, -index, item, text, memory_type, evidence, confidence))

    saved_entries = []
    for _, _, item, text, memory_type, evidence, confidence in sorted(candidates, reverse=True)[:1]:
        entry = make_memory_entry(
            text,
            memory_type=memory_type,
            source="chat",
            confidence=confidence,
            weight=item.get("weight", item.get("importance")),
            evidence=evidence or text,
        )
        saved = upsert_memory_entry(ctx.memory, entry)
        if saved:
            saved_entries.append(saved)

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

def generate_daily_memory(ctx, target_date=None):
    """Generate a daily relationship memory for yesterday without deleting raw turns."""
    target_date = target_date or (datetime.now() - timedelta(days=1))
    target_day = _day_label(target_date)
    summaries = ctx.memory.get("summaries", [])
    items = _summary_texts_for_day(summaries, target_day)
    if not items:
        return False

    daily = ctx.memory.get("daily_memories", [])
    if any(d.get("day") == target_day for d in daily):
        return False

    source_text = "\n".join(items)
    compress_prompt = (
        f"将以下 {target_day} 的原始对话整理成一条每日关系记忆索引，300-600字，从芳乃视角写。\n"
        "要求：尽量保留具体锚点，包括聊了什么具体话题、将臣大人原话的含义、芳乃当时的反应、是否有误会/约定/夸奖/计划变更、后续可回访点。\n"
        "可以用分号串联多个具体事件；不要写成笼统抒情日记。\n"
        "不要写空泛词：小糗事、很温暖、聊了很多、有些事情、很开心的一天、发生了不少事。\n"
        "如果提到糗事、约定、误会、夸奖、计划改变，必须写清楚具体是什么。\n"
        "只输出总结文本，不要加D前缀，不要加引号：\n" + source_text
    )

    msgs = [
        {"role": "system", "content": "你是朝武芳乃，正在整理和将臣大人的每日关系记忆索引。优先具体、清晰、可检索，保留以后对话能回访的细节。只输出一段完整总结。"},
        {"role": "user", "content": compress_prompt}
    ]

    try:
        result = call_ai(msgs, expect_json=False, enable_thinking=False, endpoint="daily_memory")
        if result and isinstance(result, str) and result.strip():
            text = result.strip()[:900]
            daily.append({"day": target_day, "text": f"{target_day}：{text}"})
            ctx.memory["daily_memories"] = daily[-DAILY_MEMORY_LIMIT:]
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])
            return True
    except Exception:
        pass
    return False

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
