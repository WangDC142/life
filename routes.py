import random
import re
import time
from datetime import datetime

from flask import jsonify, request, send_from_directory

from ai_client import call_ai, describe_media
from config import IMAGE_OUTPUT_DIR
from image_service import (
    harvest_image_jobs,
    proactive_event_wants_photo,
    reply_allows_photo,
    submit_yoshino_photo_task,
    wants_photo,
)
from life_engine import MOOD_DYNAMICS, get_game_time, time_of_day
from memory_store import (
    _is_duplicate,
    generate_daily_memory,
    handle_goal_update,
    handle_memory_updates,
    save_data,
    save_memory,
    update_turn_image,
    write_diary,
)
from prompt_builder import build_proactive_context, build_system_prompt


def register_routes(app, ctx):
    @app.route('/')
    def index():
        return send_from_directory('.', 'index.html')

    @app.route(f'/{IMAGE_OUTPUT_DIR}/<path:filename>')
    def generated_image(filename):
        return send_from_directory(IMAGE_OUTPUT_DIR, filename)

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
                    "game_time": time_str or get_game_time()[3],
                }
                ctx.memory["pending_messages"].append(delivery)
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
                ctx.memory["pending_messages"] = ctx.memory["pending_messages"][-5:]
                save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])
            return deliveries
        except Exception as exc:
            print(f"[ImageAPI] harvest failed: {exc}")
            return []
        finally:
            ctx.image_lock.release()

    def submit_photo_job(source, turn_id="", user_text="", event_desc="", reply=""):
        try:
            job = submit_yoshino_photo_task(
                ctx,
                source=source,
                turn_id=turn_id,
                user_text=user_text,
                event_desc=event_desc,
                reply=reply,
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

    @app.route('/api/chat', methods=['POST'])
    def chat():

        data = request.json
        user_msg = data.get('message', '')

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
            if not image_b64 and wants_photo(user_msg):
                reply = "信号刚才抖了一下，不过照片这件事我记下了。那我先试着拍庭院，拍好了再发给您。"
                ctx.engine.loneliness = max(5, ctx.engine.loneliness - 15)
                ctx.engine.last_contact = time.time()
                ctx.memory["pending_messages"] = []
                turn_id = save_memory(ctx, user_msg, reply)
                job = submit_photo_job("chat_fallback", turn_id=turn_id, user_text=user_msg, reply=reply)
                image_pending = bool(job)
                save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])
                return jsonify({
                    "reply": reply,
                    "image": "",
                    "media_type": "image",
                    "image_pending": image_pending,
                    "stats": stats_dict(),
                    "mood": ctx.engine.mood,
                    "activity": ctx.engine.activity,
                    "game_time": get_game_time()[3],
                    "game_day": get_game_time()[0],
                    "time_desc": time_of_day(get_game_time()[1])
                })
            return jsonify({"reply": "（信号好像断了...）", "stats": stats_dict()})

        apply_emotional_inertia(res.get("new_stress", ctx.engine.stress), res.get("mood", ctx.engine.mood))
        ctx.engine.energy = clamp(res.get("new_energy", ctx.engine.energy))
        reply = res.get("message_to_user", "...")
        ctx.engine.apply_plan_update(res.get("plan_update"), user_msg, reply)
        image_pending = bool(not image_b64 and wants_photo(user_msg) and reply_allows_photo(reply))

        # 互动后降低寂寞感
        ctx.engine.loneliness = max(5, ctx.engine.loneliness - 25)
        ctx.engine.last_contact = time.time()

        # 用户发消息说明前端活跃，清空待投递消息
        ctx.memory["pending_messages"] = []

        # 保存记忆
        turn_id = save_memory(
            ctx,
            user_msg,
            reply,
        )
        if image_pending:
            job = submit_photo_job("chat", turn_id=turn_id, user_text=user_msg, reply=reply)
            image_pending = bool(job)
        handle_memory_updates(ctx, res.get("memory_updates", []), user_msg, reply)
        handle_goal_update(ctx, res.get("goal_update", ""))
        save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])

        return jsonify({
            "reply": reply,
            "image": "",
            "media_type": "image",
            "image_pending": image_pending,
            "stats": stats_dict(),
            "mood": ctx.engine.mood,
            "activity": ctx.engine.activity,
            "game_time": get_game_time()[3],
            "game_day": get_game_time()[0],
            "time_desc": time_of_day(get_game_time()[1])
        })

    @app.route('/api/init', methods=['GET'])
    def init():

        # 同步引擎状态到记忆
        ctx.engine.stress = ctx.memory["stats"].get("stress", ctx.engine.stress)
        ctx.engine.energy = ctx.memory["stats"].get("energy", ctx.engine.energy)

        game_day, game_hour, _, time_str = get_game_time()
        pending = ctx.memory.get("pending_messages", [])
        history = [
            {
                "ts": item.get("ts", ""),
                "user": item.get("user", ""),
                "assistant": item.get("assistant", ""),
                "image": item.get("image", ""),
                "media_type": item.get("media_type", "image"),
                "image_caption": item.get("image_caption", ""),
            }
            for item in ctx.memory.get("summaries", [])[-50:]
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
        """前端轮询：生活引擎tick + 主动消息检查"""

        # 每天深夜写日记（21点后，每天一次，用 _pending_events 中的事件）
        game_day, game_hour, _, time_str = get_game_time()
        ready_images = harvest_ready_images(game_day, time_str)
        if ready_images:
            item = ready_images[0]
            return jsonify({
                "has_message": True,
                "reply": item.get("text", ""),
                "image": item.get("image", ""),
                "media_type": item.get("media_type", "image"),
                "msg_id": item.get("id", ""),
                "stats": stats_dict(),
                "mood": ctx.engine.mood,
                "activity": ctx.engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })
        if ctx.ai_lock.acquire(blocking=False):
            try:
                generate_daily_memory(ctx)
            except Exception:
                pass
            finally:
                ctx.ai_lock.release()

        if game_hour >= 21 and ctx.last_diary_date != game_day and ctx.ai_lock.acquire(blocking=False):
            try:
                write_diary(ctx)
            except Exception:
                pass
            finally:
                ctx.last_diary_date = game_day
                ctx.ai_lock.release()

        # 推进生活模拟
        event = ctx.engine.tick()

        # 没有新事件
        if event is None:
            return jsonify({
                "has_message": False,
                "stats": stats_dict(),
                "mood": ctx.engine.mood,
                "activity": ctx.engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })

        event_desc, ai_prompt, urgency = event

        # 硬事件直接进 self_memories，普通事件进 _pending_events（经过去重）
        is_hard = event_desc in {"久违的晴天，空气里还有雨水的味道", "今天下了大雪，神社的屋顶都白了",
                                  "新学期开始了"}
        # 也匹配祭典和考试相关
        if not is_hard:
            is_hard = "祭" in event_desc or event_desc.startswith("考试周") or event_desc.startswith("今天是")

        if is_hard:
            hw_text = f"{game_day}：{event_desc}"
            existing_hw = {e.get("text", "") for e in ctx.memory.get("self_memories", [])}
            if hw_text not in existing_hw:
                ctx.memory["self_memories"].append({
                    "text": hw_text,
                    "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                })
        else:
            # 普通事件去重后进待写缓存
            entry_text = f"{game_day} {time_of_day(game_hour)}：{event_desc}"
            pending = ctx.memory.get("_pending_events", [])
            if not _is_duplicate(entry_text, pending):
                pending.append({"text": entry_text, "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
                ctx.memory["_pending_events"] = pending

        # 害羞过滤器：芳乃不一定每次都想说
        if not ctx.engine.should_message(urgency):
            return jsonify({
                "has_message": False,
                "stats": stats_dict(),
                "mood": ctx.engine.mood,
                "activity": ctx.engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })

        # 并发锁：如果上一次 AI 调用还在进行中，跳过本次
        if not ctx.ai_lock.acquire(blocking=False):
            return jsonify({
                "has_message": False,
                "stats": stats_dict(),
                "mood": ctx.engine.mood,
                "activity": ctx.engine.activity,
                "game_time": time_str,
                "game_day": game_day,
                "time_desc": time_of_day(game_hour)
            })

        try:
            # 芳乃决定主动发消息了
            ctx.engine.last_proactive = time.time()
            proactive_context = build_proactive_context(ctx, event_desc, ai_prompt)

            active_prompt = (
                f"【重要】现在你想主动找将臣大人说话。\n"
                f"现在是 {game_day} {time_of_day(game_hour)} {time_str}。\n"
                f"原因：{event_desc}\n"
                f"{ai_prompt}\n"
                f"{ctx.engine.task_context_text()}\n"
                f"【与这次主动话题相关的最近记忆】\n{proactive_context}\n"
                f"你现在的心情是{ctx.engine.mood}。\n"
                f"注意：你是主动发起聊天的人。请根据此刻的时段自然地开场（不要晚上说中午好之类）。直接输出JSON，message_to_user 是你主动说的话。\n"
                f"如果相关记忆显示这个话题刚聊过，就不要当成第一次提起；请写成延续、补充或又想起，例如“刚才说到……我后来又看了一眼”。如果没有相关记忆，就自然开启新话题。\n"
                f"主动开场只围绕一个主话题说，不要一次塞进三四件事；可以害羞，但不要自我否定、不要说“请忘掉/当作没听到/真是不知廉耻”。如果是因为想念或想分享生活而开口，要带一点恋人间的期待，比如想让他知道、想听他怎么说、想把此刻留给他。\n"
                f"要求: 必须以JSON格式回复，包含 persona 要求的全部字段；没有计划变更时 plan_update={{\"type\":\"none\",\"accepted\":false}}。"
            )

            messages = [
                {"role": "system", "content": build_system_prompt(ctx)},
                {"role": "user", "content": active_prompt},
            ]
            res = call_ai(messages, endpoint="proactive")

            if not res:
                return jsonify({
                    "has_message": False,
                    "stats": stats_dict(),
                    "mood": ctx.engine.mood,
                    "activity": ctx.engine.activity,
                    "game_time": time_str,
                    "game_day": game_day,
                    "time_desc": time_of_day(game_hour)
                })

            apply_emotional_inertia(res.get("new_stress", ctx.engine.stress), res.get("mood", ctx.engine.mood))
            ctx.engine.energy = clamp(res.get("new_energy", ctx.engine.energy))
            reply = res.get("message_to_user", "")
            ctx.engine.apply_plan_update(res.get("plan_update"), event_desc, reply)
            image_pending = bool(proactive_event_wants_photo(event_desc, ai_prompt) and reply_allows_photo(reply))

            ctx.engine.loneliness = max(5, ctx.engine.loneliness - 20)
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
            ctx.memory["pending_messages"].append({
                "id": msg_id,
                "text": reply,
                "image": "",
                "media_type": "image",
                "event_desc": event_desc,
                "game_day": game_day,
                "game_time": time_str
            })
            if image_pending:
                job = submit_photo_job("proactive", turn_id=turn_id, event_desc=event_desc, reply=reply)
                image_pending = bool(job)
            # 只保留最近 5 条未投递
            ctx.memory["pending_messages"] = ctx.memory["pending_messages"][-5:]
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])

            return jsonify({
                "has_message": True,
                "reply": reply,
                "image": "",
                "media_type": "image",
                "image_pending": image_pending,
                "event_desc": event_desc,
                "msg_id": msg_id,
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
            "recent_turn_count": len(ctx.memory.get("summaries", [])),
            "recent_events": ctx.engine.recent_events[-5:] if ctx.engine.recent_events else [],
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

    @app.route('/api/ack', methods=['POST'])
    def ack():
        """前端确认收到主动消息，从待投递队列中移除"""
        data = request.json
        msg_id = data.get('msg_id', '')
        if msg_id:
            ctx.memory["pending_messages"] = [
                m for m in ctx.memory.get("pending_messages", [])
                if m.get("id") != msg_id
            ]
            save_data(ctx, {"stress": ctx.engine.stress, "energy": ctx.engine.energy}, ctx.memory["summaries"])
        return jsonify({"ok": True})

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

