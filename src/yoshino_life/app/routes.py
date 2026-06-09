import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

from flask import jsonify, request, send_from_directory

from src.yoshino_life.ai.client import call_ai, describe_media
from src.yoshino_life.config import (
    ASSETS_DIR,
    DEBUG_PROMPT_DIR,
    IMAGE_OUTPUT_DIR,
    IMAGE_PUBLIC_PATH,
    WEB_DIR,
)
from src.yoshino_life.media.image.jobs import (
    harvest_image_jobs,
    judge_yoshino_photo,
    submit_yoshino_photo_task,
)
from src.yoshino_life.life.engine import MOOD_DYNAMICS, get_game_time, time_of_day
from src.yoshino_life.memory.store import (
    archive_due_self_memories,
    generate_daily_memory,
    handle_goal_update,
    handle_memory_updates,
    queue_life_event,
    save_data,
    save_memory,
    update_turn_image,
)
from src.yoshino_life.ai.prompts import (
    build_daily_planner_prompt,
    build_plan_judge_prompt,
    build_proactive_context,
    build_proactive_judge_prompt,
    build_system_prompt,
)
from src.yoshino_life.media.voice.service import voice_service


def register_routes(app, ctx):
    PENDING_TTL_SECONDS = 30 * 60
    PENDING_MAX_ITEMS = 20
    PENDING_MAX_DELIVERY_COUNT = 3
    BACKGROUND_AI_RETRY_SECONDS = 60 * 60
    PROACTIVE_TIMEOUT_COOLDOWN_SECONDS = 30 * 60

    def readable_runtime_time(ts):
        if not ts:
            return ""
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    REMOVED_DELIVERY_LOG_LIMIT = 30

    def turn_by_id(turn_id):
        if not turn_id:
            return {}
        for turn in ctx.memory.get("turns", []):
            if isinstance(turn, dict) and turn.get("id") == turn_id:
                return turn
        return {}

    def time_from_ts(ts, fallback=""):
        if not ts:
            return fallback
        match = re.search(r"T(\d{2}:\d{2})", str(ts))
        return match.group(1) if match else fallback

    def day_from_ts(ts, fallback=""):
        if not ts:
            return fallback
        try:
            return datetime.strptime(str(ts)[:10], "%Y-%m-%d").strftime("%m月%d日")
        except Exception:
            return fallback

    def delivery_client_id():
        if request.method == "GET":
            return (request.args.get("client_id") or "").strip()
        payload = request.get_json(silent=True) or {}
        return (payload.get("client_id") or "").strip()

    def _delivery_debug():
        return ctx.memory.setdefault("delivery_debug", {"recent_removed": []})

    def record_removed_delivery(item, reason, client_id=""):
        if not isinstance(item, dict):
            return
        debug = _delivery_debug()
        removed = debug.setdefault("recent_removed", [])
        removed.append({
            "id": item.get("id", ""),
            "kind": item.get("kind", ""),
            "reason": reason,
            "client_id": client_id,
            "removed_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "game_day": item.get("game_day", ""),
            "game_time": item.get("game_time", ""),
            "created_at": item.get("created_at", item.get("ts", "")),
            "delivery_count": item.get("delivery_count", 0),
            "text_preview": (item.get("text") or "")[:80],
            "has_image": bool(item.get("image")),
        })
        debug["recent_removed"] = removed[-REMOVED_DELIVERY_LOG_LIMIT:]

    def parse_ts_seconds(ts):
        try:
            return datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S").timestamp()
        except Exception:
            return 0

    def cleanup_pending_messages(game_day=""):
        now = time.time()
        kept = []
        for item in ctx.memory.get("pending_messages", []):
            created_ts = parse_ts_seconds(item.get("created_at") or item.get("ts"))
            expired = bool(created_ts and now - created_ts > PENDING_TTL_SECONDS)
            stale_day = bool(game_day and item.get("game_day") and item.get("game_day") != game_day)
            overdelivered = int(item.get("delivery_count", 0) or 0) >= PENDING_MAX_DELIVERY_COUNT
            if expired:
                record_removed_delivery(item, "expired")
            elif stale_day:
                record_removed_delivery(item, "stale_day")
            elif overdelivered:
                record_removed_delivery(item, "overdelivered")
            else:
                kept.append(item)
        if len(kept) > PENDING_MAX_ITEMS:
            overflow = kept[:-PENDING_MAX_ITEMS]
            for item in overflow:
                record_removed_delivery(item, "overflow")
            kept = kept[-PENDING_MAX_ITEMS:]
        ctx.memory["pending_messages"] = kept
        return kept

    def enqueue_pending_message(item, kind):
        if not isinstance(item, dict):
            return item
        now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        item.setdefault("id", str(int(time.time() * 1000)))
        item.setdefault("kind", kind)
        item.setdefault("status", "pending")
        item.setdefault("created_at", item.get("ts", now_iso))
        item.setdefault("expires_at", datetime.fromtimestamp(time.time() + PENDING_TTL_SECONDS).strftime("%Y-%m-%dT%H:%M:%S"))
        item.setdefault("delivery_count", 0)
        item.setdefault("delivered_at", "")
        item.setdefault("last_client_id", "")
        ctx.memory.setdefault("pending_messages", []).append(item)
        cleanup_pending_messages(item.get("game_day", ""))
        return item

    def pending_for_client(client_id, game_day=""):
        pending = cleanup_pending_messages(game_day)
        if game_day:
            pending = [
                item for item in pending
                if item.get("game_day") == game_day
                or (not item.get("game_day") and day_from_ts(item.get("ts", ""), "") == game_day)
            ]
        return pending

    def mark_delivered(item, client_id=""):
        if not isinstance(item, dict):
            return
        item["delivery_count"] = int(item.get("delivery_count", 0) or 0) + 1
        item["delivered_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        item["last_client_id"] = client_id
        item["status"] = "delivered"

    def archive_personal_life_if_due():
        if not ctx.ai_lock.acquire(blocking=False):
            return None
        try:
            return archive_due_self_memories(ctx)
        except Exception as exc:
            print(f"[LifeMemory] archive failed: {exc}")
            return None
        finally:
            ctx.ai_lock.release()

    def life_event_kind(event_desc, is_hard):
        if is_hard:
            return "hard"
        feeling_only_markers = (
            "想念涌上心头",
            "午休时偷偷想了一下",
            "忽然有点想撒娇",
            "就寝中时想起",
        )
        if any(marker in event_desc for marker in feeling_only_markers):
            return "feeling"
        return "task"

    def no_poll_message_response(game_day, game_hour, time_str):
        return jsonify({
            "has_message": False,
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "activity": ctx.engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour)
        })

    def active_image_jobs():
        return [
            job for job in ctx.memory.get("image_jobs", [])
            if isinstance(job, dict) and job.get("status") in {"submitted", "queued", "running"}
        ]

    def is_hard_life_event(event_desc):
        hard = event_desc in {"久违的晴天，空气里还有雨水的味道", "今天下了大雪，神社的屋顶都白了",
                              "新学期开始了"}
        return hard or "祭" in event_desc or event_desc.startswith("考试周") or event_desc.startswith("今天是")

    def should_call_proactive_judge(candidate_event, game_hour):
        if active_image_jobs():
            return False
        now = time.time()
        current_task = ctx.engine.current_task or {}
        current_task_id = current_task.get("id", "")
        idle_minutes = (now - ctx.engine.last_contact) / 60 if ctx.engine.last_contact else 9999
        proactive_gap = (now - ctx.engine.last_proactive) / 60 if ctx.engine.last_proactive else 9999

        interval = 20
        if candidate_event:
            interval = min(interval, 5)
        if ctx.engine.loneliness >= 65 or idle_minutes >= 180:
            interval = min(interval, 8)
        if current_task_id and current_task_id != getattr(ctx.engine, "last_judge_task_id", ""):
            interval = min(interval, 5)
        if current_task.get("status") == "free":
            interval = min(interval, 10)
        if idle_minutes < 15:
            interval = max(interval, 30)
        if proactive_gap < 30:
            interval = max(interval, 45)
        if current_task and not current_task.get("interruptible", True):
            interval = max(interval, 45)
        if game_hour < 6:
            interval = max(interval, 60)

        last_judge = getattr(ctx.engine, "last_proactive_judge", 0)
        dynamic_next_allowed = last_judge + interval * 60 if last_judge else 0
        ai_next_allowed = getattr(ctx.engine, "next_proactive_judge_after", 0)
        return now >= max(dynamic_next_allowed, ai_next_allowed)

    def mark_proactive_judge_checked(decision, candidate_event):
        now = time.time()
        ctx.engine.last_proactive_judge = now
        current_task = ctx.engine.current_task or {}
        ctx.engine.last_judge_task_id = current_task.get("id", "")
        cooldown = 20
        if isinstance(decision, dict):
            try:
                cooldown = int(decision.get("cooldown_minutes", cooldown))
            except (TypeError, ValueError):
                cooldown = 20
        if candidate_event and (not isinstance(decision, dict) or not decision.get("should_message")):
            cooldown = min(cooldown, 10)
        cooldown = max(5, min(120, cooldown))
        ctx.engine.next_proactive_judge_after = now + cooldown * 60

    def call_daily_planner(payload):
        prompt = build_daily_planner_prompt(ctx, payload)
        return call_ai(
            [{"role": "user", "content": prompt}],
            enable_thinking=False,
            endpoint="daily_planner",
            attempts=1,
            timeout=90,
        )

    ctx.engine.orchestrator.daily_planner = call_daily_planner

    def prepare_today_if_due():
        if not ctx.engine.needs_today_preparation():
            return
        if not background_ai_allowed("_daily_planner_retry_after"):
            return
        if not ctx.ai_lock.acquire(blocking=False):
            return
        try:
            day = get_game_time()[0]
            payload = ctx.engine.planner_prompt_data(day)
            result = call_daily_planner(payload)
            prepared = ctx.engine.prepare_plan(day, source="daily_planner", daily_plan=result, overwrite=True)
            if isinstance(prepared, dict) and prepared.get("source") == "daily_planner":
                ctx.memory["_daily_planner_retry_after"] = 0
            else:
                delay_background_ai("_daily_planner_retry_after", PROACTIVE_TIMEOUT_COOLDOWN_SECONDS)
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
        except Exception as exc:
            print(f"[LifePlan] prepare failed: {exc}")
            day = get_game_time()[0]
            ctx.engine.prepare_plan(day, source="rule_fallback")
            delay_background_ai("_daily_planner_retry_after", PROACTIVE_TIMEOUT_COOLDOWN_SECONDS)
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
        finally:
            ctx.ai_lock.release()

    def background_ai_allowed(key):
        return time.time() >= float(ctx.memory.get(key, 0) or 0)

    def delay_background_ai(key, seconds=BACKGROUND_AI_RETRY_SECONDS):
        ctx.memory[key] = time.time() + seconds

    def archive_personal_life_if_due_throttled():
        if not background_ai_allowed("_self_memory_retry_after"):
            return 0
        try:
            completed = archive_personal_life_if_due()
            if completed is None:
                delay_background_ai("_self_memory_retry_after")
            elif completed:
                ctx.memory["_self_memory_retry_after"] = 0
            return completed
        except Exception:
            delay_background_ai("_self_memory_retry_after")
            return 0

    def generate_daily_memory_throttled():
        if not background_ai_allowed("_daily_memory_retry_after"):
            return False
        before_count = len(ctx.memory.get("daily_memories", []))
        result = generate_daily_memory(ctx)
        after_count = len(ctx.memory.get("daily_memories", []))
        if result or after_count > before_count:
            ctx.memory["_daily_memory_retry_after"] = 0
        else:
            delay_background_ai("_daily_memory_retry_after")
        return result

    @app.route('/')
    def index():
        return send_from_directory(WEB_DIR, 'index.html')

    @app.route('/debug/life')
    def life_debug_page():
        return send_from_directory(WEB_DIR, 'life_debug.html')

    @app.route(f'/{IMAGE_PUBLIC_PATH}/<path:filename>')
    def generated_image(filename):
        return send_from_directory(IMAGE_OUTPUT_DIR, filename)

    @app.route('/assets/<path:filename>')
    def asset_file(filename):
        return send_from_directory(ASSETS_DIR, filename)

    @app.route('/api/voice/status', methods=['GET'])
    def voice_status():
        return jsonify(voice_service.status())

    @app.route('/api/voice/settings', methods=['GET', 'POST'])
    def voice_settings():
        if request.method == 'GET':
            return jsonify({"ok": True, "settings": voice_service.get_settings(), "status": voice_service.status()})
        data = request.get_json(silent=True) or {}
        try:
            settings = voice_service.update_settings(data)
            return jsonify({"ok": True, "settings": settings, "status": voice_service.status()})
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc), "settings": voice_service.get_settings()}), 400

    @app.route('/api/voice/asr', methods=['POST'])
    def voice_asr():
        audio = request.files.get("audio")
        if not audio:
            return jsonify({"ok": False, "text": "", "error": "missing audio file"}), 400
        try:
            wav_bytes = audio.read()
            text = voice_service.transcribe_wav_bytes(wav_bytes)
            return jsonify({"ok": True, "text": text})
        except Exception as exc:
            return jsonify({"ok": False, "text": "", "error": str(exc)}), 400

    @app.route('/api/voice/tts', methods=['POST'])
    def voice_tts():
        data = request.get_json(silent=True) or {}
        text = (data.get("text") or "").strip()
        force = bool(data.get("force"))
        try:
            audio_path = Path(voice_service.synthesize_reply(text, force=force))
            return jsonify({
                "ok": True,
                "audio_url": f"/api/voice/audio/{audio_path.name}",
            })
        except Exception as exc:
            return jsonify({"ok": False, "audio_url": "", "error": str(exc)}), 400

    @app.route('/api/voice/audio/<filename>', methods=['GET'])
    def voice_audio(filename):
        return send_from_directory(voice_service.cache_dir, filename)

    def harvest_ready_images(game_day=None, time_str=None):
        if not ctx.image_lock.acquire(blocking=False):
            return []
        try:
            before = ctx.memory.get("image_jobs", [])
            before_snapshot = repr(before)
            completed, jobs = harvest_image_jobs(before)
            ctx.memory["image_jobs"] = jobs
            deliveries = []
            for item in completed:
                source_turn = turn_by_id(item.get("turn_id", ""))
                delivery_ts = source_turn.get("ts") or item.get("created_at") or item.get("updated_at") or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                update_turn_image(
                    ctx,
                    item.get("turn_id", ""),
                    image=item.get("image", ""),
                    media_type=item.get("media_type", "image"),
                    image_caption=item.get("caption", ""),
                    image_status="ready",
                    image_job_id=item.get("job_id", ""),
                )
                msg_id = f"{int(time.time() * 1000)}_{item.get('job_id', '')}"
                delivery = {
                    "id": msg_id,
                    "text": "",
                    "image": item.get("image", ""),
                    "media_type": item.get("media_type", "image"),
                    "image_caption": item.get("caption", ""),
                    "game_day": game_day or get_game_time()[0],
                    "game_time": time_from_ts(delivery_ts, time_str or get_game_time()[3]),
                    "ts": delivery_ts,
                }
                enqueue_pending_message(delivery, "image_ready")
                deliveries.append(delivery)
            for job in jobs:
                if isinstance(job, dict) and job.get("status") == "failed":
                    update_turn_image(
                        ctx,
                        job.get("turn_id", ""),
                        image_status="failed",
                        image_job_id=job.get("id", ""),
                    )
            if completed or repr(jobs) != before_snapshot:
                save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
            return deliveries
        except Exception as exc:
            print(f"[ImageAPI] harvest failed: {exc}")
            return []
        finally:
            ctx.image_lock.release()

    def submit_photo_job(source, turn_id="", user_text="", image_description="", event_desc="", ai_prompt="", reply="", image_decision=None):
        decision = image_decision
        if decision is None:
            decision = judge_yoshino_photo(
                ctx,
                user_text=user_text,
                image_description=image_description,
                event_desc=event_desc,
                ai_prompt=ai_prompt,
                reply=reply,
            )
        if not isinstance(decision, dict) or not decision.get("should_generate"):
            return None
        try:
            job = submit_yoshino_photo_task(
                ctx,
                source=source,
                turn_id=turn_id,
                user_text=user_text,
                event_desc=event_desc,
                reply=reply,
                image_decision=decision,
            )
        except Exception as exc:
            print(f"[ImageAPI] submit failed: {exc}")
            update_turn_image(ctx, turn_id, image_status="failed")
            return None
        with ctx.image_lock:
            ctx.memory.setdefault("image_jobs", []).append(job)
            ctx.memory["image_jobs"] = ctx.memory["image_jobs"][-20:]
            update_turn_image(
                ctx,
                turn_id,
                image_caption=job.get("caption", ""),
                image_status="pending",
                image_job_id=job.get("id", ""),
            )
        return job

    def poll_message_response(item, game_day, game_hour, time_str):
        mark_delivered(item, delivery_client_id())
        item_ts = item.get("ts", "")
        item_time = item.get("game_time") or time_from_ts(item_ts, time_str)
        return jsonify({
            "has_message": True,
            "reply": item.get("text", ""),
            "image": item.get("image", ""),
            "media_type": item.get("media_type", "image"),
            "image_pending": False,
            "event_desc": item.get("event_desc", ""),
            "msg_id": item.get("id", ""),
            "message_ts": item_ts,
            "message_time": item_time,
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "activity": ctx.engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour),
        })

    @app.route('/api/chat', methods=['POST'])
    def chat():

        data = request.json
        user_msg = data.get('message', '')
        archive_personal_life_if_due_throttled()

        # 图片描述（Kimi 视觉皮层）
        image_b64 = data.get('image', '')
        media_type = data.get('media_type', 'image')
        image_desc = describe_media(image_b64, media_type) if image_b64 else ""
        if not user_msg.strip() and not image_desc:
            return jsonify({"reply": "将臣大人，您什么都没说呢...", "stats": stats_dict()})

        # 如果只发图没说话，给一个默认消息
        display_msg = user_msg.strip() if user_msg.strip() else "（发来了一张照片）"

        # 刷新系统时间上下文（传入用户消息用于语义检索，含图片描述）
        ctx.engine.note_user_interruption(user_msg)

        user_content = display_msg
        if image_desc:
            user_content += f"\n[系统提示：将臣大人刚才发了一张照片。照片的视觉描述如下：{image_desc}]"
        messages = [
            {"role": "system", "content": build_system_prompt(ctx, user_query=user_msg, image_description=image_desc)},
            {"role": "user", "content": user_content},
        ]
        res = call_ai(messages, endpoint="chat")

        if not res:
            return jsonify({"reply": "（信号好像断了...）", "stats": stats_dict()})

        apply_emotional_inertia(res.get("new_stress", ctx.engine.stress), res.get("mood", ctx.engine.mood))
        ctx.engine.energy = clamp(res.get("new_energy", ctx.engine.energy))
        reply = res.get("message_to_user", "...")
        plan_update = call_plan_judge(user_msg, reply)
        ctx.engine.apply_plan_update(plan_update, user_msg, reply)
        image_decision = judge_yoshino_photo(
            ctx,
            user_text=user_msg,
            image_description=image_desc,
            reply=reply,
        )
        image_pending = bool(isinstance(image_decision, dict) and image_decision.get("should_generate"))
        if image_pending:
            ctx.engine.note_user_life_request(user_msg, "根据独立生图判断，稍后实际尝试拍摄并分享二次元世界的图片", reply)
        else:
            ctx.engine.note_user_life_request(user_msg, "答应把将臣大人的请求记进今天稍后的安排", reply)

        # 互动后降低寂寞感
        ctx.engine.loneliness = max(5, ctx.engine.loneliness - 25)
        ctx.engine.last_contact = time.time()

        # 保存记忆
        turn_id = save_memory(
            ctx,
            user_msg,
            reply,
        )
        if image_pending:
            job = submit_photo_job(
                "chat",
                turn_id=turn_id,
                user_text=user_msg,
                image_description=image_desc,
                reply=reply,
                image_decision=image_decision,
            )
            image_pending = bool(job)
        handle_memory_updates(ctx, res.get("memory_updates", []), user_msg, reply)
        handle_goal_update(ctx, res.get("goal_update", ""))
        save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])

        return jsonify({
            "reply": reply,
            "image": "",
            "media_type": "image",
            "image_pending": image_pending,
            "message_time": get_game_time()[3],
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "activity": ctx.engine.activity,
            "game_time": get_game_time()[3],
            "game_day": get_game_time()[0],
            "time_desc": time_of_day(get_game_time()[1])
        })

    @app.route('/api/init', methods=['GET'])
    def init():

        archive_personal_life_if_due_throttled()
        prepare_today_if_due()
        # 同步引擎状态到记忆
        ctx.engine.stress = ctx.memory["stats"].get("stress", ctx.engine.stress)
        ctx.engine.energy = ctx.memory["stats"].get("energy", ctx.engine.energy)

        game_day, game_hour, _, time_str = get_game_time()
        pending = pending_for_client(delivery_client_id(), game_day)
        history = [
            {
                "ts": item.get("ts", ""),
                "user": item.get("user", ""),
                "assistant": item.get("assistant", ""),
                "image": item.get("image", ""),
                "media_type": item.get("media_type", "image"),
                "image_caption": item.get("image_caption", ""),
            }
            for item in ctx.memory.get("display_history", [])[-30:]
            if isinstance(item, dict) and ("user" in item or "assistant" in item)
        ]

        return jsonify({
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "activity": ctx.engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour),
            "history": history,
            "pending_messages": pending
        })

    @app.route('/api/poll', methods=['GET'])
    def poll():
        """前端轮询：生活引擎 tick + 独立 proactive_judge 主动消息检查"""

        game_day, game_hour, _, time_str = get_game_time()
        pending = pending_for_client(delivery_client_id(), game_day)
        if pending:
            return poll_message_response(pending[0], game_day, game_hour, time_str)
        ready_images = harvest_ready_images(game_day, time_str)
        if ready_images:
            return poll_message_response(ready_images[0], game_day, game_hour, time_str)
        archive_personal_life_if_due_throttled()
        prepare_today_if_due()
        if ctx.ai_lock.acquire(blocking=False):
            try:
                generate_daily_memory_throttled()
            except Exception:
                pass
            finally:
                ctx.ai_lock.release()

        # 推进生活模拟
        candidate_event = ctx.engine.tick()

        if not should_call_proactive_judge(candidate_event, game_hour):
            return no_poll_message_response(game_day, game_hour, time_str)

        # 并发锁：如果上一次 AI 调用还在进行中，跳过本次
        if not ctx.ai_lock.acquire(blocking=False):
            return no_poll_message_response(game_day, game_hour, time_str)

        try:
            judge_prompt = build_proactive_judge_prompt(ctx, candidate_event)
            decision = call_ai(
                [{"role": "user", "content": judge_prompt}],
                enable_thinking=False,
                endpoint="proactive_judge",
                attempts=1,
                timeout=15,
            )
            mark_proactive_judge_checked(decision, candidate_event)
            if not isinstance(decision, dict) or not decision.get("should_message"):
                save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
                return no_poll_message_response(game_day, game_hour, time_str)

            event_desc = (decision.get("event_desc") or "").strip()
            ai_prompt = (decision.get("message_intent") or "").strip()
            reason_type = (decision.get("reason_type") or "quiet_share").strip()
            if not event_desc and candidate_event:
                event_desc = candidate_event.get("event_desc", "")
            if not ai_prompt and candidate_event:
                ai_prompt = candidate_event.get("ai_prompt", "")
            if not event_desc:
                event_desc = {
                    "miss_user": "安静下来时想起将臣大人",
                    "follow_up": "想接着刚才的话再说一点",
                    "quiet_share": "想分享此刻的小事",
                    "life_event": "想把此刻的生活告诉将臣大人",
                }.get(reason_type, "想主动找将臣大人说话")
            if not ai_prompt:
                ai_prompt = decision.get("reason", "") or "请围绕这次主动开口的意图，自然、克制地发一条消息。"

            proactive_context = build_proactive_context(ctx, event_desc, ai_prompt)

            active_prompt = (
                f"【重要】现在你想主动找将臣大人说话。\n"
                f"现在是 {game_day} {time_of_day(game_hour)} {time_str}。\n"
                f"主动判断类型：{reason_type}\n"
                f"原因：{event_desc}\n"
                f"这次开口的核心意图：{ai_prompt}\n"
                f"判断理由：{decision.get('reason', '')}\n"
                f"{ctx.engine.task_context_text()}\n"
                f"【与这次主动话题相关的最近记忆】\n{proactive_context}\n"
                f"你现在的心情是{ctx.engine.mood}。\n"
                f"注意：你是主动发起聊天的人。请根据此刻的时段自然地开场（不要晚上说中午好之类）。直接输出JSON，message_to_user 是你主动说的话。\n"
                f"如果相关记忆显示这个话题刚聊过，就不要当成第一次提起；请写成延续、补充或又想起，例如“刚才说到……我后来又看了一眼”。如果没有相关记忆，就自然开启新话题。\n"
                f"主动开场只围绕一个主话题说，不要一次塞进三四件事；可以害羞，但不要自我否定、不要说“请忘掉/当作没听到/真是不知廉耻”。如果是因为想念或想分享生活而开口，要带一点恋人间的期待，比如想让他知道、想听他怎么说、想把此刻留给他。\n"
                f"要求: 必须以JSON格式回复，包含 persona 要求的全部字段。"
            )

            messages = [
                {"role": "system", "content": build_system_prompt(ctx)},
                {"role": "user", "content": active_prompt},
            ]
            res = call_ai(messages, endpoint="proactive")

            if not res:
                return no_poll_message_response(game_day, game_hour, time_str)

            apply_emotional_inertia(res.get("new_stress", ctx.engine.stress), res.get("mood", ctx.engine.mood))
            ctx.engine.energy = clamp(res.get("new_energy", ctx.engine.energy))
            reply = res.get("message_to_user", "")
            if not reply.strip():
                return no_poll_message_response(game_day, game_hour, time_str)
            image_decision = None
            if decision.get("allow_image_judge"):
                image_decision = judge_yoshino_photo(
                    ctx,
                    event_desc=event_desc,
                    ai_prompt=ai_prompt,
                    reply=reply,
                )
            image_pending = bool(isinstance(image_decision, dict) and image_decision.get("should_generate"))

            ctx.engine.loneliness = max(5, ctx.engine.loneliness - 20)
            ctx.engine.last_proactive = time.time()
            ctx.engine.last_contact = time.time()

            turn_id = save_memory(
                ctx,
                "",
                reply,
            )
            handle_memory_updates(ctx, res.get("memory_updates", []), "", reply)
            handle_goal_update(ctx, res.get("goal_update", ""))

            # 持久化待投递消息（防止前端丢失）
            msg_id = str(int(time.time() * 1000))
            message_ts = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            delivery = enqueue_pending_message({
                "id": msg_id,
                "text": reply,
                "image": "",
                "media_type": "image",
                "event_desc": event_desc,
                "reason_type": reason_type,
                "message_intent": ai_prompt,
                "judge_reason": decision.get("reason", ""),
                "game_day": game_day,
                "game_time": time_str,
                "ts": message_ts,
            }, "proactive_text")
            used_candidate_event = bool(
                candidate_event and (
                    reason_type == "life_event"
                    or event_desc == candidate_event.get("event_desc", "")
                )
            )
            if used_candidate_event:
                ctx.engine.commit_life_candidate(candidate_event)
                hard = is_hard_life_event(event_desc)
                queue_life_event(
                    ctx,
                    day=game_day,
                    period=time_of_day(game_hour),
                    kind=life_event_kind(event_desc, hard),
                    text=event_desc,
                )
            if image_pending:
                job = submit_photo_job(
                    "proactive",
                    turn_id=turn_id,
                    event_desc=event_desc,
                    ai_prompt=ai_prompt,
                    reply=reply,
                    image_decision=image_decision,
                )
                image_pending = bool(job)
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
            return jsonify({
                "has_message": True,
                "reply": reply,
                "image": "",
                "media_type": "image",
                "image_pending": image_pending,
                "event_desc": event_desc,
                "msg_id": msg_id,
                "message_ts": message_ts,
                "message_time": time_str,
                "stats": stats_dict(),
                "mood": ctx.engine.mood,
                "activity": ctx.engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })
        finally:
            ctx.ai_lock.release()

    @app.route('/api/state', methods=['GET'])
    def state():
        """获取芳乃当前完整状态（调试用）"""
        game_day, game_hour, _, time_str = get_game_time()
        return jsonify({
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "loneliness": ctx.engine.loneliness,
            "activity": ctx.engine.activity,
            "game_time": time_str,
            "game_day": game_day,
            "time_desc": time_of_day(game_hour),
            "recent_turn_count": len(ctx.memory.get("turns", [])),
            "recent_events": ctx.engine.recent_events[-5:] if ctx.engine.recent_events else [],
            "vector_memory": ctx.vector_memory.status() if getattr(ctx, "vector_memory", None) else {"enabled": False},
            "world": {
                "weather": ctx.engine.weather_engine.current,
                "atmosphere": {k: round(v, 3) for k, v in ctx.engine.world.dimensions.items()},
                "season": ctx.engine.calendar.get_season(),
                "weekday": ctx.engine.calendar.get_weekday_jp(),
                "stress_baseline": ctx.engine.stress_baseline,
                "energy_modifier": round(ctx.engine.energy_modifier, 3),
            },
            "life": ctx.engine.debug_life_state()
        })

    def recent_prompt_debug(limit=8):
        path = Path(DEBUG_PROMPT_DIR) / f"{datetime.now().strftime('%Y-%m-%d')}.jsonl"
        if not path.exists():
            return []
        rows = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[-80:]
        except Exception:
            return []
        for line in reversed(lines):
            if len(rows) >= limit:
                break
            try:
                item = json.loads(line)
            except Exception:
                continue
            raw_response = item.get("raw_response", "") or ""
            if not isinstance(raw_response, str):
                raw_response = json.dumps(raw_response, ensure_ascii=False)
            rows.append({
                "ts": item.get("ts", ""),
                "endpoint": item.get("endpoint", ""),
                "expect_json": item.get("expect_json", True),
                "parsed_json": item.get("parsed_json"),
                "error": item.get("error", ""),
                "raw_response": raw_response[:220],
            })
        return list(reversed(rows))

    @app.route('/api/debug/life', methods=['GET'])
    def debug_life_snapshot():
        """只读调试快照：不 tick、不投递、不 ack。"""
        game_day, game_hour, _, time_str = get_game_time()
        life = ctx.engine.debug_life_state()
        pending_events = ctx.memory.get("_pending_events", [])
        turns = ctx.memory.get("turns", [])
        return jsonify({
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "clock": {
                "game_day": game_day,
                "game_time": time_str,
                "time_desc": time_of_day(game_hour),
            },
            "engine": {
                "activity": ctx.engine.activity,
                "mood": ctx.engine.mood,
                "mood_counter": ctx.engine.mood_counter,
                "stress": round(ctx.engine.stress, 2),
                "energy": round(ctx.engine.energy, 2),
                "loneliness": round(ctx.engine.loneliness, 2),
                "last_event_time": ctx.engine.last_event_time,
                "last_contact": ctx.engine.last_contact,
                "last_contact_readable": readable_runtime_time(ctx.engine.last_contact),
                "last_proactive": ctx.engine.last_proactive,
                "last_proactive_readable": readable_runtime_time(ctx.engine.last_proactive),
                "last_proactive_judge": getattr(ctx.engine, "last_proactive_judge", 0),
                "next_proactive_judge_after": getattr(ctx.engine, "next_proactive_judge_after", 0),
            },
            "world": {
                "weather": ctx.engine.weather_engine.current,
                "season": ctx.engine.calendar.get_season(),
                "weekday": ctx.engine.calendar.get_weekday_jp(),
                "atmosphere": {k: round(v, 3) for k, v in ctx.engine.world.dimensions.items()},
                "stress_baseline": ctx.engine.stress_baseline,
                "energy_modifier": round(ctx.engine.energy_modifier, 3),
            },
            "life": life,
            "delivery": {
                "pending_messages": ctx.memory.get("pending_messages", []),
                "delivery_debug": ctx.memory.get("delivery_debug", {}),
                "image_jobs": ctx.memory.get("image_jobs", [])[-10:],
            },
            "memory": {
                "pending_events": pending_events[-20:],
                "self_memories": ctx.memory.get("self_memories", [])[-8:],
                "daily_memories": ctx.memory.get("daily_memories", [])[-8:],
                "recent_turns": turns[-12:],
                "counts": {
                    "turns": len(turns),
                    "pending_events": len(pending_events),
                    "self_memories": len(ctx.memory.get("self_memories", [])),
                    "daily_memories": len(ctx.memory.get("daily_memories", [])),
                    "pending_messages": len(ctx.memory.get("pending_messages", [])),
                    "image_jobs": len(ctx.memory.get("image_jobs", [])),
                },
            },
            "vector_memory": ctx.vector_memory.status() if getattr(ctx, "vector_memory", None) else {"enabled": False},
            "recent_ai_calls": recent_prompt_debug(),
        })

    @app.route('/api/ack', methods=['POST'])
    def ack():
        """前端确认收到主动消息，从待投递队列中移除"""
        data = request.json
        msg_id = data.get('msg_id', '')
        client_id = (data.get("client_id") or "").strip()
        if msg_id:
            remaining = []
            for item in ctx.memory.get("pending_messages", []):
                if item.get("id") == msg_id:
                    record_removed_delivery(item, "acked", client_id)
                    continue
                remaining.append(item)
            ctx.memory["pending_messages"] = remaining
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["turns"])
        return jsonify({"ok": True})

    def call_plan_judge(user_msg, yoshino_reply):
        """调用独立的 plan judge AI，判断计划变更 + 管理未来约定。"""
        if not user_msg or not user_msg.strip():
            return {"type": "none", "accepted": False}
        prompt = build_plan_judge_prompt(ctx, user_msg, yoshino_reply)
        try:
            result = call_ai(
                [{"role": "user", "content": prompt}],
                enable_thinking=False,
                endpoint="plan_judge",
            )
        except Exception:
            return {"type": "none", "accepted": False}

        if isinstance(result, dict):
            # Process cancel first, then create (for change-date scenarios)
            cancel = result.get("cancel_future_commitment")
            if isinstance(cancel, dict) and (cancel.get("date") or cancel.get("slot_hint")):
                ctx.engine.cancel_future_commitment(
                    cancel.get("date", ""),
                    cancel.get("slot_hint", ""),
                    cancel.get("title", ""),
                )
            fc = result.get("future_commitment")
            if isinstance(fc, dict) and fc.get("date") and fc.get("title"):
                ctx.engine.add_future_commitment(
                    fc["date"],
                    fc.get("slot_hint", "flexible"),
                    fc["title"],
                    fc.get("detail", ""),
                    "user_request",
                )

        if isinstance(result, dict) and result.get("type"):
            return result
        return {"type": "none", "accepted": False}

    def apply_emotional_inertia(ai_stress, ai_mood):
        """情绪惯性：stress 平滑过渡 + mood 概率切换"""
        old_stress = ctx.engine.stress
        old_mood = ctx.engine.mood

        # 1. Stress 平滑（按目标 mood 区分升降速度），世界氛围影响下限
        dyn = MOOD_DYNAMICS.get(ai_mood, {"rise": 0.5, "fall": 0.5})
        factor = dyn["rise"] if ai_stress > old_stress else dyn["fall"]
        smoothed = int(old_stress * (1 - factor) + ai_stress * factor)
        ctx.engine.stress = clamp(max(smoothed, ctx.engine.stress_baseline))

        # 2. Mood 概率切换
        if ai_mood != old_mood:
            stress_delta = abs(ctx.engine.stress - old_stress)
            p = ctx.engine.mood_counter * 0.25 + stress_delta / 40 + 0.2
            if random.random() < min(p, 1.0):
                ctx.engine.mood = ai_mood
                ctx.engine.mood_counter = 0
            else:
                ctx.engine.mood_counter += 1
        else:
            ctx.engine.mood_counter += 1

    def stats_dict():
        return {"stress": round(ctx.engine.stress), "energy": round(ctx.engine.energy)}

    def clamp(v, lo=5, hi=95):
        return max(lo, min(hi, int(v)))
