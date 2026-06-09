import json
import os
import re
import uuid
from datetime import datetime, timedelta

from src.yoshino_life.ai.client import call_ai
from src.yoshino_life.config import (
    MEMORY_CONVERSATION_FILE,
    MEMORY_DELIVERY_FILE,
    MEMORY_DIR,
    MEMORY_FILE,
    MEMORY_LIFE_FILE,
    MEMORY_PROFILE_FILE,
    PERSONA_FILE,
)
from src.yoshino_life.life.engine import WeatherEngine, WorldState, get_game_time, time_of_day
from src.yoshino_life.memory.search import conversation_text
from src.yoshino_life.memory.quality import make_memory_entry, upsert_memory_entry

TURN_LIMIT = 150
DISPLAY_HISTORY_LIMIT = 30
DAILY_MEMORY_LIMIT = 30
SELF_MEMORY_LIMIT = 90
PROFILE_CORE_REBUILD_MIGRATION = "profile_core_rebuild_v1"


def _memory_path(filename):
    return os.path.join(MEMORY_DIR, filename)


def _default_memory():
    return {
        "stats": {"stress": 50, "energy": 60},
        "turns": [],
        "daily_memories": [],
        "profile_memories": [],
        "memory_migrations": [],
        "inner_goals": [],
        "pending_messages": [],
        "delivery_debug": {"recent_removed": []},
        "display_history": [],
        "image_jobs": [],
        "self_memories": [],
        "_pending_events": [],
        "life_state": {},
        "world_state": {},
        "last_self_memory_date": "",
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


def _parse_saved_time(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _latest_saved_contact_time(memory):
    candidates = []
    for collection_name in ("turns", "display_history"):
        for entry in memory.get(collection_name, []) or []:
            if not isinstance(entry, dict):
                continue
            ts = _parse_saved_time(entry.get("ts"))
            if ts:
                candidates.append(ts)
    return max(candidates) if candidates else None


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
    legacy_turns = legacy.get("turns", legacy.get("summaries", []))
    memory["turns"] = _merge_unique_text_entries(memory.get("turns", []), legacy_turns)[-TURN_LIMIT:]
    memory["daily_memories"] = _merge_daily_memories(memory.get("daily_memories", []), legacy.get("daily_memories", []))[-DAILY_MEMORY_LIMIT:]
    memory["self_memories"] = _merge_unique_text_entries(memory.get("self_memories", []), legacy.get("self_memories", []))[-90:]
    memory["_pending_events"] = _merge_unique_text_entries(memory.get("_pending_events", []), legacy.get("_pending_events", []))
    memory["inner_goals"] = _merge_goals(memory.get("inner_goals", []), legacy.get("inner_goals", []))[-5:]
    memory["pending_messages"] = legacy.get("pending_messages", memory.get("pending_messages", []))
    memory["last_interaction"] = legacy.get("last_interaction", memory.get("last_interaction", datetime.now().strftime("%Y-%m-%d %H:%M")))
    if legacy.get("world_state"):
        memory["world_state"] = legacy["world_state"]
    if legacy.get("last_self_memory_date") or legacy.get("last_diary_date"):
        memory["last_self_memory_date"] = legacy.get("last_self_memory_date") or legacy.get("last_diary_date")
    if legacy.get("last_event_time"):
        memory["last_event_time"] = legacy["last_event_time"]
    return memory


def _load_split_memory():
    memory = _default_memory()
    profile = _read_json(_memory_path(MEMORY_PROFILE_FILE), {})
    conversation = _read_json(_memory_path(MEMORY_CONVERSATION_FILE), {})
    life = _read_json(_memory_path(MEMORY_LIFE_FILE), {})
    delivery = _read_json(_memory_path(MEMORY_DELIVERY_FILE), {})

    memory.update({
        "stats": profile.get("stats", memory["stats"]),
        "profile_memories": profile.get("profile_memories", []),
        "memory_migrations": profile.get("memory_migrations", []),
        "inner_goals": profile.get("inner_goals", []),
        "turns": conversation.get("turns", conversation.get("summaries", [])),
        "daily_memories": conversation.get("daily_memories", []),
        "self_memories": life.get("self_memories", []),
        "_pending_events": life.get("_pending_events", []),
        "life_state": life.get("life_state", {}),
        "world_state": life.get("world_state", {}),
        "last_self_memory_date": life.get("last_self_memory_date", life.get("last_diary_date", "")),
        "last_event_time": life.get("last_event_time"),
        "last_interaction": life.get("last_interaction", memory["last_interaction"]),
        "pending_messages": delivery.get("pending_messages", []),
        "delivery_debug": delivery.get("delivery_debug", {"recent_removed": []}),
        "display_history": delivery.get("display_history", []),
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
        "profile_memories": _retrievable_profile_memories(memory.get("profile_memories", [])),
        "memory_migrations": memory.get("memory_migrations", []),
        "inner_goals": memory.get("inner_goals", [])[-5:],
    }
    conversation = {
        "turns": memory.get("turns", [])[-TURN_LIMIT:],
        "daily_memories": memory.get("daily_memories", [])[-DAILY_MEMORY_LIMIT:],
    }
    life = {
        "self_memories": memory.get("self_memories", [])[-90:],
        "_pending_events": memory.get("_pending_events", []),
        "life_state": memory.get("life_state", {}),
        "world_state": memory.get("world_state", {}),
        "last_self_memory_date": memory.get("last_self_memory_date", memory.get("last_diary_date", "")),
        "last_event_time": memory.get("last_event_time"),
        "last_interaction": memory.get("last_interaction", datetime.now().strftime("%Y-%m-%d %H:%M")),
    }
    delivery = {
        "pending_messages": memory.get("pending_messages", []),
        "delivery_debug": memory.get("delivery_debug", {"recent_removed": []}),
        "display_history": memory.get("display_history", [])[-DISPLAY_HISTORY_LIMIT:],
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
    if "memory_migrations" not in memory:
        memory["memory_migrations"] = []
        needs_save = True
    for key in ["profile_memories", "daily_memories", "inner_goals", "pending_messages", "display_history", "image_jobs", "self_memories", "_pending_events"]:
        if key not in memory:
            memory[key] = []
            needs_save = True
    if "life_state" not in memory:
        memory["life_state"] = {}
        needs_save = True

    # 向后兼容：旧格式 summaries/turns（纯文本列表）→ 对象格式
    if "turns" not in memory and "summaries" in memory:
        memory["turns"] = memory.pop("summaries")
        needs_save = True
    turns = memory.get("turns", [])
    if turns and isinstance(turns[0], str):
        memory["turns"] = [
            {"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
            for s in turns
        ]
        needs_save = True
    if len(memory.get("turns", [])) > TURN_LIMIT:
        memory["turns"] = memory["turns"][-TURN_LIMIT:]
        needs_save = True
    if not memory.get("display_history") and memory.get("turns"):
        memory["display_history"] = [
            {
                "id": t.get("id", ""),
                "ts": t.get("ts", ""),
                "user": t.get("user", ""),
                "assistant": t.get("assistant", ""),
                **({k: t[k] for k in ("image", "media_type", "image_caption", "image_status", "image_job_id") if isinstance(t, dict) and t.get(k)}),
            }
            for t in memory.get("turns", [])[-DISPLAY_HISTORY_LIMIT:]
            if isinstance(t, dict)
        ]
        needs_save = True

    # 清理废弃键
    for old_key in ["user_facts", "chat_memories", "memory_entries"]:
        if old_key in memory:
            del memory[old_key]
            needs_save = True
    if _rebuild_profile_core_once(memory):
        needs_save = True
    retrievable_profile = _retrievable_profile_memories(memory.get("profile_memories", []))
    if retrievable_profile != memory.get("profile_memories", []):
        memory["profile_memories"] = retrievable_profile
        needs_save = True

    # 修复后立即写回磁盘，防止文件与内存不一致
    if needs_save:
        cleaned = []
        for s in memory["turns"][-TURN_LIMIT:]:
            if isinstance(s, str):
                cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
            else:
                cleaned.append(s)
        data = {
            "stats": memory.get("stats", {"stress": 50, "energy": 60}),
            "turns": cleaned,
            "daily_memories": memory["daily_memories"][-DAILY_MEMORY_LIMIT:],
            "profile_memories": _retrievable_profile_memories(memory.get("profile_memories", [])),
            "memory_migrations": memory.get("memory_migrations", []),
            "inner_goals": memory["inner_goals"][-5:],
            "pending_messages": memory["pending_messages"],
            "display_history": memory["display_history"][-DISPLAY_HISTORY_LIMIT:],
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
    latest_contact = _latest_saved_contact_time(memory)
    if latest_contact:
        engine.last_contact = latest_contact.timestamp()
    memory["life_state"] = engine.life_state_dict()
    # 无需 else —— engine.__init__ 已用默认值初始化

    # 恢复计时器，避免重启丢失进度
    last_self_memory_date = ""
    saved_self_memory_date = memory.get("last_self_memory_date") or memory.pop("last_diary_date", "")
    if saved_self_memory_date:
        last_self_memory_date = saved_self_memory_date
    saved_event_time = memory.get("last_event_time")
    if saved_event_time:
        engine.last_event_time = saved_event_time

    memory["life_state"] = engine.life_state_dict()
    memory["world_state"] = {
        **engine.weather_engine.to_dict(),
        **engine.world.to_dict(),
    }
    _write_split_memory(memory)

    return persona, memory, last_self_memory_date

def save_data(ctx, stats, turns):
    # 防御：强制所有 turn 为对象格式，防止字符串混入导致格式回退
    cleaned = []
    for s in turns[-TURN_LIMIT:]:
        if isinstance(s, str):
            cleaned.append({"text": s, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
        else:
            cleaned.append(s)
    data = {
        "stats": stats,
        "turns": cleaned,
        "daily_memories": ctx.memory.get("daily_memories", [])[-DAILY_MEMORY_LIMIT:],
        "profile_memories": _retrievable_profile_memories(ctx.memory.get("profile_memories", [])),
        "memory_migrations": ctx.memory.get("memory_migrations", []),
        "inner_goals": ctx.memory.get("inner_goals", [])[-5:],
        "pending_messages": ctx.memory.get("pending_messages", []),
        "delivery_debug": ctx.memory.get("delivery_debug", {"recent_removed": []}),
        "display_history": ctx.memory.get("display_history", [])[-DISPLAY_HISTORY_LIMIT:],
        "self_memories": ctx.memory.get("self_memories", [])[-90:],
        "_pending_events": ctx.memory.get("_pending_events", []),
        "life_state": ctx.engine.life_state_dict(),
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "world_state": {
            **ctx.engine.weather_engine.to_dict(),
            **ctx.engine.world.to_dict(),
        },
        "last_self_memory_date": ctx.last_self_memory_date,
        "last_event_time": ctx.engine.last_event_time,
    }
    ctx.memory.update(data)
    _write_split_memory(ctx.memory)
    vector_memory = getattr(ctx, "vector_memory", None)
    if vector_memory:
        vector_memory.schedule_sync()


def _append_display_history(ctx, turn):
    if not isinstance(turn, dict):
        return
    item = {
        "id": turn.get("id", ""),
        "ts": turn.get("ts", datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
        "user": turn.get("user", ""),
        "assistant": turn.get("assistant", ""),
    }
    for key in ("image", "media_type", "image_caption", "image_status", "image_job_id"):
        if turn.get(key):
            item[key] = turn[key]
    display = ctx.memory.setdefault("display_history", [])
    display.append(item)
    ctx.memory["display_history"] = display[-DISPLAY_HISTORY_LIMIT:]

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
    ctx.memory["turns"].append(turn)
    ctx.memory["turns"] = ctx.memory["turns"][-TURN_LIMIT:]
    _append_display_history(ctx, turn)
    return turn["id"]


def update_turn_image(ctx, turn_id, *, image="", media_type="image", image_caption="", image_status="", image_job_id=""):
    if not turn_id:
        return False
    for turn in ctx.memory.get("turns", []):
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
        for display_turn in ctx.memory.get("display_history", []):
            if isinstance(display_turn, dict) and display_turn.get("id") == turn_id:
                if image:
                    display_turn["image"] = image
                    display_turn["media_type"] = media_type or "image"
                if image_caption:
                    display_turn["image_caption"] = image_caption
                if image_status:
                    display_turn["image_status"] = image_status
                if image_job_id:
                    display_turn["image_job_id"] = image_job_id
                break
        return True
    return False


def _turn_day_key(entry):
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


def _turn_texts_for_day(turns, day_key):
    texts = []
    for entry in turns:
        if _turn_day_key(entry) != day_key:
            continue
        text = conversation_text(entry)
        if text:
            texts.append(text)
    return texts

PROFILE_USER_FACT_MARKERS = [
    "我是", "我的工作", "我工作", "我在", "我住", "我来自", "我有",
    "我养", "我会", "我的家", "我的学校",
    "我对", "我不能", "我没法", "我喝不了", "我吃不了", "过敏",
]
PROFILE_PREFERENCE_MARKERS = [
    "我喜欢", "我讨厌", "我不喜欢", "我偏好", "我习惯", "我爱吃",
    "我不爱", "我的口味", "我口味",
    "我比较喜欢", "我更喜欢", "我挺喜欢", "我最喜欢",
]
PROFILE_RELATIONSHIP_MARKERS = [
    "我也是", "我爱你", "我喜欢你", "答应你", "我答应", "约定",
    "承诺", "一定会", "一起去", "等着我", "第一个分享", "第一个告诉",
]

PROFILE_MEMORY_ALLOWED_TYPES = {"user_fact", "preference", "relationship_progress"}
PROFILE_MEMORY_TYPE_WEIGHT = {
    "user_fact": 0.9,
    "preference": 1.0,
    "relationship_progress": 1.1,
}


def _retrievable_profile_memories(entries):
    return [
        entry for entry in entries
        if isinstance(entry, dict)
        and entry.get("status") == "active"
        and entry.get("type") in PROFILE_MEMORY_ALLOWED_TYPES
    ][-120:]


PROFILE_CORE_SEEDS = [
    ("core_user_work", "user_fact", "将臣大人的工作是写代码。", "将臣大人明确说过自己的工作是写代码。"),
    ("core_pref_messi", "preference", "将臣大人是梅西的粉丝。", "将臣大人明确说过自己是梅西的粉丝。"),
    ("core_pref_flavor", "preference", "将臣大人口味偏重。", "将臣大人明确表达过自己的口味偏重。"),
    ("core_pref_rain", "preference", "将臣大人喜欢雨声，觉得在雨声中入睡很安心。", "将臣大人明确说过自己喜欢雨声。"),
    ("core_rel_confession", "relationship_progress", "将臣大人在520回应芳乃的告白说“我也是”。", "将臣大人明确回应芳乃的告白说“我也是”。"),
    ("core_rel_cat_cafe", "relationship_progress", "将臣大人与芳乃约定以后一起去猫咪咖啡店。", "将臣大人与芳乃明确谈定一起去猫咪咖啡店。"),
    ("core_rel_sky_share", "relationship_progress", "将臣大人承诺看到好看的天空或景色会优先分享给芳乃。", "将臣大人明确承诺看到好看的场景会先分享给芳乃。"),
]


def _rebuild_profile_core_once(memory):
    migrations = memory.setdefault("memory_migrations", [])
    if PROFILE_CORE_REBUILD_MIGRATION in migrations:
        return False

    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    entries = []

    for entry_id, memory_type, text, evidence in PROFILE_CORE_SEEDS:
        entry = make_memory_entry(
            text,
            memory_type=memory_type,
            source="core_rebuild",
            confidence=0.98,
            weight=0.95,
            evidence=evidence,
        )
        entry["id"] = entry_id
        entry["status"] = "active"
        entry["rebuilt_at"] = now
        entries.append(entry)

    memory["profile_memories"] = entries
    migrations.append(PROFILE_CORE_REBUILD_MIGRATION)
    return True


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

    if memory_type in ("user_fact", "preference"):
        if "将臣大人" not in text or text.startswith("芳乃"):
            return False
    if memory_type == "user_fact":
        return _profile_has_marker(user_text, PROFILE_USER_FACT_MARKERS)
    if memory_type == "preference":
        return _profile_has_marker(user_text, PROFILE_PREFERENCE_MARKERS)
    if memory_type == "relationship_progress":
        if "将臣大人" not in text:
            return False
        return _profile_has_marker(user_text, PROFILE_RELATIONSHIP_MARKERS)
    return False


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
    for _, _, item, text, memory_type, evidence, confidence in sorted(candidates, reverse=True)[:2]:
        entry = make_memory_entry(
            text,
            memory_type=memory_type,
            source="chat",
            confidence=confidence,
            weight=item.get("weight", item.get("importance")),
            evidence=evidence or text,
        )
        if not entry or entry.get("status") != "active":
            continue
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
    turns = ctx.memory.get("turns", [])
    items = _turn_texts_for_day(turns, target_day)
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
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
            return True
    except Exception:
        pass
    return False

def _pending_event_day(entry):
    if not isinstance(entry, dict):
        return ""
    if entry.get("day"):
        return entry["day"]
    text = entry.get("text", "")
    match = re.match(r"(\d{1,2}月\d{1,2}日)", text)
    if match:
        return match.group(1)
    try:
        return _day_label(datetime.strptime(entry.get("ts", ""), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return ""


def _is_duplicate(entry_text, pending_events, hours=24, day="", kind=""):
    """Check duplicates within the same day/kind while reading old entries safely."""
    if not pending_events:
        return False
    now = datetime.now()
    new_words = set(re.findall(r'[一-鿿]{2,}', entry_text))
    for ev in pending_events:
        if day and _pending_event_day(ev) != day:
            continue
        if kind and ev.get("kind") and ev.get("kind") != kind:
            continue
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


def queue_life_event(ctx, day, period, kind, text):
    """Queue a traceable personal-life event for end-of-day indexing."""
    if kind not in {"hard", "task", "feeling"} or not text or not text.strip():
        return False
    pending = ctx.memory.setdefault("_pending_events", [])
    text = text.strip()
    if _is_duplicate(text, pending, day=day, kind=kind):
        return False
    pending.append({
        "day": day,
        "period": period,
        "kind": kind,
        "text": text,
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    })
    return True


def _due_pending_days(ctx, now=None):
    now = now or datetime.now()
    if now.hour < 2:
        return []
    candidates = {}
    for entry in ctx.memory.get("_pending_events", []):
        day = _pending_event_day(entry)
        ts = entry.get("ts", "") if isinstance(entry, dict) else ""
        try:
            event_date = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S").date()
        except ValueError:
            continue
        if event_date < now.date():
            candidates.setdefault(day, event_date)
    return [day for day, _ in sorted(candidates.items(), key=lambda item: item[1]) if day]


def write_self_memory(ctx, target_day=None):
    """Write one factual personal-life index for a completed day."""
    pending = ctx.memory.get("_pending_events", [])
    if not pending:
        return False
    target_day = target_day or _day_label(datetime.now() - timedelta(days=1))
    target_events = [event for event in pending if _pending_event_day(event) == target_day]
    if not target_events:
        return False

    factual_events = [
        event for event in target_events
        if not isinstance(event, dict) or event.get("kind", "task") in {"hard", "task"}
    ]
    remaining = [event for event in pending if _pending_event_day(event) != target_day]

    # Feelings without an external life anchor should not become long-term memories.
    if not factual_events:
        ctx.memory["_pending_events"] = remaining
        ctx.last_self_memory_date = target_day
        save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
        return True

    ordered = sorted(target_events, key=lambda entry: entry.get("ts", "") if isinstance(entry, dict) else "")
    items = "\n".join(
        f"- [{event.get('period', '')}/{event.get('kind', 'task')}] {event.get('text', '')}"
        for event in ordered
        if isinstance(event, dict) and event.get("text")
    )

    prompt = (
        f"请把以下 {target_day} 的结构化生活事件整理为一条“芳乃个人生活事件纪要”。\n"
        f"【事件证据】\n{items}\n\n"
        "要求：\n"
        "- 输出80-260字，事件较多时可适当延长，但不要超过400字。\n"
        "- 按时间顺序写清活动、发生的事和可确认的结果；以事实为主。\n"
        "- feeling 事件只能依附于某项实际生活事件提及，最多一句，不可主导全文。\n"
        "- 只能使用事件证据中的事实，不得虚构将臣大人说过的话、承诺、回应或共同经历。\n"
        "- 不要写梦境、想象中的对话、小说式动作或抒情独白。\n"
        "- 不要用“仿佛他在身边”“好像听见他说”“心里暖暖的”“特别的一天”代替事实。\n"
        "- 只输出纪要正文，不要重复日期标签，不要加标题或引号。"
    )

    msgs = [
        {"role": "system", "content": "你在整理芳乃已发生的个人生活事件。输出必须清晰、可核验、可检索，不写散文，不补充输入中没有发生的事实。"},
        {"role": "user", "content": prompt}
    ]

    result = call_ai(msgs, expect_json=False, enable_thinking=False, endpoint="self_memory")
    if result and isinstance(result, str) and result.strip():
        self_memory_entry = f"{target_day}：{result.strip()[:400]}"
        existing = [
            entry for entry in ctx.memory.get("self_memories", [])
            if not (isinstance(entry, dict) and entry.get("text", "").startswith(f"{target_day}："))
        ]
        existing.append({
            "text": self_memory_entry,
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        })
        ctx.memory["self_memories"] = existing[-SELF_MEMORY_LIMIT:]
        ctx.memory["_pending_events"] = remaining
        ctx.last_self_memory_date = target_day
        save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
        return True
    return False


def archive_due_self_memories(ctx, now=None):
    """Generate overdue personal-life indexes oldest first; failures remain queued."""
    completed = 0
    for day in _due_pending_days(ctx, now=now):
        if not write_self_memory(ctx, target_day=day):
            break
        completed += 1
    return completed
