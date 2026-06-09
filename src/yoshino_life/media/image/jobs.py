import base64
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from src.yoshino_life.ai.client import call_ai
from src.yoshino_life.config import (
    ASSETS_DIR,
    DEBUG_PROMPT_DIR,
    IMAGE_API_BASE_URL,
    IMAGE_API_KEY,
    IMAGE_MODEL,
    IMAGE_OUTPUT_DIR,
    IMAGE_PUBLIC_PATH,
    IMAGE_SIZE,
    IMAGE_TIMEOUT,
    PROMPT_DEBUG_LOG,
)
from .client import ImageAPI, ImageAPIError
from src.yoshino_life.life.engine import get_game_time, time_of_day


RESOURCE_DIR = Path(ASSETS_DIR)
REFERENCE_FILES = {
    "casual": RESOURCE_DIR / "character_refs" / "常服三视图.png",
    "miko": RESOURCE_DIR / "character_refs" / "巫女服三视图.png",
    "shrine": RESOURCE_DIR / "backgrounds" / "神社.webp",
}
REFERENCE_POLICIES = {
    "none": [],
    "casual": ["casual"],
    "miko": ["miko"],
    "shrine": ["shrine"],
    "casual_shrine": ["casual", "shrine"],
    "miko_shrine": ["miko", "shrine"],
}
SCENE_TYPES = {"portrait", "daily_object", "scenery", "mood_snapshot"}


def judge_yoshino_photo(ctx, *, user_text="", image_description="", event_desc="", ai_prompt="", reply=""):
    """Ask a focused AI whether Yoshino should generate a 2D-world image."""
    prompt = _build_image_judge_prompt(
        ctx,
        user_text=user_text,
        image_description=image_description,
        event_desc=event_desc,
        ai_prompt=ai_prompt,
        reply=reply,
    )
    try:
        result = call_ai(
            [{"role": "user", "content": prompt}],
            enable_thinking=False,
            endpoint="image_judge",
        )
    except Exception as exc:
        print(f"[ImageJudge] failed: {exc}")
        return None
    return normalize_image_judgement(ctx, result)


def normalize_image_judgement(ctx, result):
    """Normalize image judge JSON; invalid output means no image."""
    if not isinstance(result, dict):
        return None
    should_generate = bool(result.get("should_generate"))
    scene_type = str(result.get("scene_type") or "mood_snapshot").strip()
    if scene_type not in SCENE_TYPES:
        scene_type = "mood_snapshot"
    subject = _clean_text(result.get("subject"), limit=120)
    prompt_intent = _clean_text(result.get("prompt_intent"), limit=180)
    reason = _clean_text(result.get("reason"), limit=160)
    caption = _clean_text(result.get("caption"), limit=60)
    policy = _normalize_reference_policy(result.get("reference_policy"))

    if should_generate:
        source_text = "\n".join([subject, prompt_intent, reason, _current_task_title(ctx)])
        policy = _auto_reference_policy(ctx, policy, source_text, scene_type)
        if not caption:
            caption = build_photo_caption(subject or prompt_intent or reason)

    return {
        "should_generate": should_generate,
        "reason": reason,
        "caption": caption or "发送了一张生活照片",
        "scene_type": scene_type,
        "subject": subject,
        "reference_policy": policy,
        "prompt_intent": prompt_intent,
    }


def reference_paths_for_policy(reference_policy):
    keys = REFERENCE_POLICIES.get(_normalize_reference_policy(reference_policy), [])
    return [path for key in keys if (path := REFERENCE_FILES.get(key)) and path.exists()]


def build_photo_caption(user_text="", event_desc="", reply=""):
    for source in (user_text or "", event_desc or "", reply or ""):
        label = _caption_label(source)
        if label:
            return f"发送了一张照片：{label}"
    return "发送了一张生活照片"


def generate_yoshino_photo(ctx, *, user_text="", event_desc="", reply="", image_decision=None):
    """Generate a lightweight local photo URL for Yoshino-side messages."""
    prompt = _build_image_prompt(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    prompt_cn = _build_image_prompt_cn(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    reference_policy = _normalize_reference_policy((image_decision or {}).get("reference_policy"))
    reference_paths = reference_paths_for_policy(reference_policy)
    api = ImageAPI(IMAGE_API_BASE_URL, IMAGE_API_KEY, timeout=IMAGE_TIMEOUT)
    mode = "edit" if reference_paths else "generate"
    call_id = f"img_sync_{uuid.uuid4().hex[:16]}"
    try:
        if reference_paths:
            result = api.edit(reference_paths, prompt, model=IMAGE_MODEL, size=IMAGE_SIZE, response_format="url")
        else:
            result = api.generate(prompt, model=IMAGE_MODEL, size=IMAGE_SIZE, response_format="url")
        _write_image_prompt_debug(
            call_id=call_id,
            source="sync",
            mode=mode,
            prompt=prompt,
            prompt_cn=prompt_cn,
            image_decision=image_decision,
            reference_policy=reference_policy,
            reference_paths=reference_paths,
            result=result,
        )
    except Exception as exc:
        _write_image_prompt_debug(
            call_id=call_id,
            source="sync",
            mode=mode,
            prompt=prompt,
            prompt_cn=prompt_cn,
            image_decision=image_decision,
            reference_policy=reference_policy,
            reference_paths=reference_paths,
            error=exc,
        )
        raise
    image_url = _extract_image_url(result)
    if not image_url:
        b64 = _extract_b64(result)
        if not b64:
            raise ImageAPIError("Image API returned no image URL or b64 data", payload=result)
        path = _save_b64_image(b64)
    else:
        path = _download_image(api, image_url)
    return {
        "image": f"/{IMAGE_PUBLIC_PATH}/{path.name}",
        "media_type": "image",
        "caption": (image_decision or {}).get("caption") or build_photo_caption(user_text=user_text, event_desc=event_desc, reply=reply),
        "mode": mode,
        "reference_policy": reference_policy,
    }


def submit_yoshino_photo_task(ctx, *, source, turn_id="", user_text="", event_desc="", reply="", image_decision=None):
    """Submit an async Yoshino photo task and return local job metadata."""
    prompt = _build_image_prompt(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    prompt_cn = _build_image_prompt_cn(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    decision = image_decision or {}
    caption = decision.get("caption") or build_photo_caption(user_text=user_text, event_desc=event_desc, reply=reply)
    reference_policy = _normalize_reference_policy(decision.get("reference_policy"))
    reference_paths = reference_paths_for_policy(reference_policy)
    job_id = f"img_{uuid.uuid4().hex[:16]}"
    api = ImageAPI(IMAGE_API_BASE_URL, IMAGE_API_KEY, timeout=IMAGE_TIMEOUT)
    mode = "edit" if reference_paths else "generate"
    try:
        if reference_paths:
            result = api.create_edit_task(job_id, reference_paths, prompt, model=IMAGE_MODEL, size=IMAGE_SIZE)
        else:
            result = api.create_generation_task(job_id, prompt, model=IMAGE_MODEL, size=IMAGE_SIZE)
        _write_image_prompt_debug(
            call_id=job_id,
            source=source or "chat",
            mode=mode,
            prompt=prompt,
            prompt_cn=prompt_cn,
            image_decision=decision,
            reference_policy=reference_policy,
            reference_paths=reference_paths,
            result=result,
        )
    except Exception as exc:
        _write_image_prompt_debug(
            call_id=job_id,
            source=source or "chat",
            mode=mode,
            prompt=prompt,
            prompt_cn=prompt_cn,
            image_decision=decision,
            reference_policy=reference_policy,
            reference_paths=reference_paths,
            error=exc,
        )
        raise
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "id": job_id,
        "task_id": str(result.get("id") or job_id) if isinstance(result, dict) else job_id,
        "source": source or "chat",
        "turn_id": turn_id or "",
        "caption": caption,
        "mode": mode,
        "reference_policy": reference_policy,
        "references": [str(path) for path in reference_paths],
        "scene_type": decision.get("scene_type", ""),
        "subject": decision.get("subject", ""),
        "prompt_intent": decision.get("prompt_intent", ""),
        "status": str(result.get("status") or "queued") if isinstance(result, dict) else "queued",
        "created_at": now,
        "updated_at": now,
        "error": "",
    }


def harvest_image_jobs(image_jobs):
    """Check async image jobs, download completed images, and update job states."""
    jobs = [job for job in image_jobs or [] if isinstance(job, dict)]
    active = [
        job for job in jobs
        if str(job.get("status") or "") in {"submitted", "queued", "running"}
        and str(job.get("task_id") or job.get("id") or "")
    ]
    if not active:
        return [], jobs

    api = ImageAPI(IMAGE_API_BASE_URL, IMAGE_API_KEY, timeout=IMAGE_TIMEOUT)
    task_ids = [str(job.get("task_id") or job.get("id")) for job in active]
    result = api.get_tasks(task_ids)
    items = result.get("items") if isinstance(result, dict) else []
    by_id = {str(item.get("id")): item for item in items if isinstance(item, dict)}
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    completed = []

    for job in active:
        task_id = str(job.get("task_id") or job.get("id"))
        task = by_id.get(task_id)
        if not task:
            continue
        status = str(task.get("status") or "")
        if status in {"queued", "running"}:
            job["status"] = status
            job["updated_at"] = now
            continue
        if status == "success":
            try:
                image_url = _extract_image_url({"data": task.get("data")})
                if not image_url:
                    raise ImageAPIError("Image task returned no image URL", payload=task)
                path = _download_image(api, image_url)
                image = f"/{IMAGE_PUBLIC_PATH}/{path.name}"
                job.update({
                    "status": "ready",
                    "image": image,
                    "media_type": "image",
                    "updated_at": now,
                    "error": "",
                })
                completed.append({
                    "job_id": job.get("id", ""),
                    "turn_id": job.get("turn_id", ""),
                    "image": image,
                    "media_type": "image",
                    "caption": job.get("caption", ""),
                    "source": job.get("source", ""),
                    "mode": job.get("mode", ""),
                    "reference_policy": job.get("reference_policy", ""),
                    "created_at": job.get("created_at", ""),
                    "updated_at": now,
                })
            except Exception as exc:
                job.update({"status": "failed", "updated_at": now, "error": str(exc)})
            continue
        if status == "error":
            job.update({
                "status": "failed",
                "updated_at": now,
                "error": str(task.get("error") or "image task failed"),
            })

    compact = [
        job for job in jobs
        if str(job.get("status") or "") in {"submitted", "queued", "running"}
    ]
    terminal = [
        job for job in jobs
        if str(job.get("status") or "") not in {"submitted", "queued", "running"}
    ][-20:]
    return completed, compact + terminal


def _build_image_judge_prompt(ctx, *, user_text="", image_description="", event_desc="", ai_prompt="", reply=""):
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    game_day, game_hour, _, time_str = _safe_game_time()
    task_title = _current_task_title(ctx)
    weather = getattr(ctx.engine.weather_engine, "current", "")
    return (
        "你是芳乃聊天系统中的独立生图判断 AI。你的任务不是扮演芳乃，而是判断此刻芳乃是否应该从她的二次元世界发来一张图。\n"
        "默认 should_generate=false。只在聊天中明确提到要发图、或芳乃回复中体现出明显表达欲时才改为 true。"
        "如果芳乃回复中拒绝、推迟、不方便，或画面会打断当前情绪，则 should_generate=false。"
        "可用参考资源：casual=芳乃常服三视图，miko=芳乃巫女服三视图，shrine=神社场景。"
        "reference_policy 只能是 none/casual/miko/shrine/casual_shrine/miko_shrine。"
        "scene_type 只能是 portrait/daily_object/scenery/mood_snapshot。"
        "按日程自动倾向：神社、神乐、清扫、仪式、巫女相关用 miko；学校、放学路、日常、室内、普通聊天用 casual；神社庭院/建筑/台阶/背景加入 shrine。"
        "subject 和 prompt_intent 要写成具体、可绘制的中文图像描述；caption 也写中文。"
        "prompt_intent 必须保留用户/芳乃话语中的关键视觉细节，例如服装、发型状态、姿势、地点、表情、光线和氛围，不能泛化成“quiet moment”。"
        "非自拍情况下芳乃本人不需要出镜；根据场景判断。\n"
        "严格输出 JSON，字段为："
        "{\"should_generate\":false,\"reason\":\"\",\"caption\":\"\",\"scene_type\":\"mood_snapshot\","
        "\"subject\":\"\",\"reference_policy\":\"none\",\"prompt_intent\":\"\"}。\n\n"
        f"当前时间：{game_day} {time_of_day_label(game_hour)} {time_str}\n"
        f"当前任务：{task_title}\n"
        f"天气：{weather}\n"
        f"用户消息：{user_text or '（无）'}\n"
        f"用户媒体描述：{image_description or '（无）'}\n"
        f"主动事件：{event_desc or '（无）'}\n"
        f"主动事件提示：{ai_prompt or '（无）'}\n"
        f"芳乃刚刚实际回复：{reply or '（无）'}"
    )


def _image_prompt_parts(ctx, *, user_text="", event_desc="", reply="", image_decision=None):
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    weather = ctx.engine.weather_engine.current
    task_title = _current_task_title(ctx)
    source = "\n".join([user_text or "", event_desc or "", reply or "", task_title])
    decision = image_decision or {}
    subject = decision.get("subject") or _fallback_subject(source)
    scene_type = decision.get("scene_type") or "mood_snapshot"
    prompt_intent = decision.get("prompt_intent") or _short_intent(user_text=user_text, event_desc=event_desc, reply=reply)
    reference_policy = _normalize_reference_policy(decision.get("reference_policy"))
    light = _light_hint(source, task_title)
    composition = _composition_instruction(scene_type, reference_policy)
    reference_note = _reference_prompt_note(reference_policy)
    intent_prompt = _image_text(prompt_intent)
    subject_prompt = _image_text(subject)
    return {
        "weather": weather,
        "task_title": task_title,
        "scene_type": scene_type,
        "subject": subject_prompt,
        "intent": intent_prompt,
        "reference_policy": reference_policy,
        "light": light,
        "composition": composition,
        "reference_note": reference_note,
    }


def _build_image_prompt_cn(ctx, *, user_text="", event_desc="", reply="", image_decision=None):
    parts = _image_prompt_parts(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    return (
        "请生成一张日系恋爱视觉小说风格的二次元 CG 插画。"
        "这张图来自芳乃所在的穗织世界，像朝武芳乃自然发给将臣大人的生活片段，"
        "不是现实摄影，也不是社交媒体海报。\n"
        f"【画面主体】{parts['subject']}\n"
        f"【场景类型】{_scene_type_label(parts['scene_type'])}\n"
        f"【构图要求】{parts['composition']}\n"
        f"【地点与氛围】穗织镇 / 神社相关生活圈；天气：{str(parts['weather'])}；光线与情绪：{parts['light']}\n"
        f"【当前生活上下文】{parts['task_title']}\n"
        f"【必须体现的视觉意图】{parts['intent']}\n"
        f"【参考图使用】{parts['reference_note']}\n"
        "【画风】干净的 2D 动画插画，透明清爽的春日色彩，线条细腻，柔和光照，"
        "构图自然，有恋爱视觉小说背景 CG 或事件 CG 的质感。可以加入与当下场景相关的生活细节。\n"
        "【芳乃角色要求】如果芳乃出镜，请保持角色一致：娇小的二次元少女，极浅银白色长发，柔和的蓝紫色眼睛，"
        "表情端庄但带一点害羞和恋人间的亲近感。\n"
        "【禁止内容】不要真人摄影感，不要 3D 渲染，不要西式卡通，不要海报设计，不要可读文字，"
        "不要水印，不要聊天界面，不要明显 AI 瑕疵，不要把三视图参考图的排版照搬进画面。"
    )


def _build_image_prompt(ctx, *, user_text="", event_desc="", reply="", image_decision=None):
    return _build_image_prompt_local_en(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)


def _build_image_prompt_local_en(ctx, *, user_text="", event_desc="", reply="", image_decision=None):
    parts = _image_prompt_parts(ctx, user_text=user_text, event_desc=event_desc, reply=reply, image_decision=image_decision)
    return "\n".join([
        "Generate a Japanese romance visual novel style 2D anime CG illustration.",
        "This image comes from Yoshino Asatake's world in Hoori, like a natural private life snapshot she sends to Masomi. It must not look like real photography or a social media poster.",
        f"[Main subject] {_image_text_en(parts['subject'])}",
        f"[Scene type] {_scene_type_label_en(parts['scene_type'])}",
        f"[Composition] {_composition_instruction_en(parts['scene_type'])}",
        f"[Place and mood] Hoori town / shrine-related everyday life; weather: {_image_text_en(str(parts['weather']))}; lighting and mood: {_image_text_en(parts['light'])}",
        f"[Current life context] {_image_text_en(parts['task_title'])}",
        f"[Required visual intent] {_image_text_en(parts['intent'])}",
        f"[Reference image usage] {_reference_prompt_note_en(parts['reference_policy'])}",
        "[Art style] Clean 2D anime illustration, clear refreshing spring colors, delicate line art, soft lighting, natural composition, with the feeling of a romance visual novel background CG or event CG. Add small everyday details that fit the scene.",
        "[Yoshino character requirements] If Yoshino appears, keep her character consistent: a petite anime girl, very pale silver-white long hair, soft blue-purple eyes, a graceful expression with slight shyness and lover-like closeness.",
        "[Forbidden] No photorealism, no 3D render, no western cartoon style, no poster design, no readable text, no watermark, no chat UI, no obvious AI artifacts, and do not copy the reference sheet layout into the image.",
    ])


def _to_image_english(text):
    """Keep the image API prompt mostly ASCII to avoid shell/API charset pitfalls."""
    text = str(text or "")
    replacements = [
        ("将臣大人", "Masomi"),
        ("芳乃", "Yoshino"),
        ("穗织", "Hoori"),
        ("神社", "shrine"),
        ("庭院", "courtyard"),
        ("巫女服", "miko outfit"),
        ("神乐舞", "kagura dance"),
        ("神乐", "kagura"),
        ("日常", "everyday life"),
        ("学校", "school"),
        ("教室", "classroom"),
        ("刚洗完澡", "just after bathing"),
        ("洗完澡", "after bathing"),
        ("湿发", "damp hair"),
        ("身穿简约睡衣", "wearing simple pajamas"),
        ("简约睡衣", "simple pajamas"),
        ("睡衣", "pajamas"),
        ("坐在床边", "sitting on the edge of the bed"),
        ("床边", "edge of the bed"),
        ("榻榻米", "tatami mat"),
        ("面向镜头", "facing the camera"),
        ("略带羞涩", "slightly shy"),
        ("可爱表情", "cute expression"),
        ("房间内光线柔和", "soft room lighting"),
        ("光线柔和", "soft lighting"),
        ("氛围私密温馨", "private and warm atmosphere"),
        ("私密温馨", "private and warm"),
        ("房间", "room"),
        ("作业", "homework"),
        ("笔记", "notes"),
        ("照片", "image"),
        ("晴", "clear weather"),
        ("晴朗", "clear weather"),
        ("小雨", "light rain"),
        ("大雨", "heavy rain"),
        ("阴", "cloudy weather"),
        ("自然光，生活感", "natural light, casual everyday mood"),
        ("夜晚，灯笼和室内暖光，画面略暗但能辨认", "night, lantern light and warm indoor light, slightly dim but readable"),
        ("傍晚，夕光柔和", "evening, soft sunset light"),
        ("雨后湿润，光线柔和", "after-rain humidity, soft light"),
        ("想把此刻分享给将臣大人", "she wants to share this moment with Masomi"),
    ]
    for source, target in replacements:
        text = text.replace(source, target)
    return text


def _image_text(text, fallback="the quiet moment Yoshino wants to share with Masomi"):
    text = str(text or "").strip()
    if not text:
        return "芳乃想分享给将臣大人的安静生活片段" if fallback else ""
    return text


def _image_text_en(text, fallback="the quiet moment Yoshino wants to share with Masomi"):
    text = _to_image_english(str(text or "").strip())
    if not text:
        return fallback
    if re.search(r"[\u4e00-\u9fff]", text):
        ascii_text = re.sub(r"[^\x20-\x7E]+", " ", text)
        ascii_text = re.sub(r"\s+", " ", ascii_text).strip(" .,;:!?")
        if len(ascii_text) >= 8:
            return f"{ascii_text}. Original visual details: {text}"
        return f"{fallback}. Original visual details: {text}"
    return text


def translate_image_prompt(prompt_cn):
    prompt_cn = str(prompt_cn or "").strip()
    if not prompt_cn:
        return ""
    translator_prompt = (
        "你是图像生成提示词翻译器。请把下面中文提示词完整翻译成自然、准确、适合图像生成模型的英文提示词。\n"
        "要求：\n"
        "1. 只输出英文提示词，不要 JSON，不要解释，不要 Markdown。\n"
        "2. 保留所有视觉细节，包括人物、服装、发型状态、姿势、表情、地点、光线、氛围、参考图使用和禁止项。\n"
        "3. 不要新增中文，不要保留中文原文，不要写 Original visual details。\n"
        "4. 保持分段标签结构，可将【画面主体】译为 [Main subject]。\n\n"
        f"{prompt_cn}"
    )
    try:
        result = call_ai(
            [{"role": "user", "content": translator_prompt}],
            expect_json=False,
            enable_thinking=False,
            endpoint="image_prompt_translate",
        )
    except Exception as exc:
        print(f"[ImagePromptTranslate] failed: {exc}")
        return ""
    text = str(result or "").strip()
    if not text or re.search(r"[\u4e00-\u9fff]", text):
        return ""
    return text


def _clean_text(value, limit=120):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _normalize_reference_policy(value):
    policy = str(value or "none").strip().lower()
    return policy if policy in REFERENCE_POLICIES else "none"


def _auto_reference_policy(ctx, policy, source_text, scene_type):
    text = f"{source_text or ''}\n{_current_task_title(ctx)}"
    wants_shrine = any(word in text for word in ("神社", "庭院", "台阶", "神乐", "巫女", "清扫", "仪式", "参拜", "shrine", "courtyard", "kagura", "miko"))
    wants_miko = any(word in text for word in ("神乐", "巫女", "清扫", "仪式", "祭", "shrine maiden", "miko", "kagura"))
    wants_casual = any(word in text for word in ("学校", "教室", "放学", "日常", "房间", "作业", "笔记", "school", "classroom", "homework", "daily"))

    if policy != "none":
        keys = set(REFERENCE_POLICIES.get(policy, []))
        if wants_shrine:
            keys.add("shrine")
        if wants_miko:
            keys.discard("casual")
            keys.add("miko")
        elif wants_casual and scene_type != "scenery":
            keys.add("casual")
        return _policy_from_keys(keys)

    if scene_type == "scenery" and wants_shrine:
        return "shrine"
    if wants_miko and wants_shrine:
        return "miko_shrine"
    if wants_miko:
        return "miko"
    if wants_shrine and scene_type != "scenery":
        return "casual_shrine"
    if wants_casual and scene_type != "scenery":
        return "casual"
    return policy


def _policy_from_keys(keys):
    key_set = {key for key in keys if key in REFERENCE_FILES}
    if key_set == {"casual", "shrine"}:
        return "casual_shrine"
    if key_set == {"miko", "shrine"}:
        return "miko_shrine"
    if "miko" in key_set:
        return "miko"
    if "casual" in key_set:
        return "casual"
    if "shrine" in key_set:
        return "shrine"
    return "none"


def _composition_instruction(scene_type, reference_policy):
    if scene_type == "portrait":
        return "芳乃是画面主体，构图像自然抓拍的人像或半身视觉小说事件 CG。"
    if scene_type == "daily_object":
        return "聚焦日常物件、手边细节或近景，芳乃可以只局部入镜，前提是画面自然。"
    if scene_type == "scenery":
        return "聚焦地点和氛围，芳乃可以不出镜，也可以只是远处很小的身影。"
    return "捕捉安静的情绪瞬间，留出自然空间，像一张私密的视觉日记。"


def _composition_instruction_en(scene_type):
    if scene_type == "portrait":
        return "Yoshino is the main subject, framed like a natural candid portrait or half-body visual novel event CG."
    if scene_type == "daily_object":
        return "Focus on an everyday object, hand-side detail, or close-up; Yoshino may be only partially visible if natural."
    if scene_type == "scenery":
        return "Focus on the place and atmosphere; Yoshino may be absent or appear only as a small distant figure."
    return "Capture a quiet emotional moment with natural empty space, like a private visual diary."


def _scene_type_label(scene_type):
    labels = {
        "portrait": "人物/自拍感人像",
        "daily_object": "日常物件或手边细节",
        "scenery": "风景与地点氛围",
        "mood_snapshot": "情绪片段",
    }
    return labels.get(scene_type, "情绪片段")


def _scene_type_label_en(scene_type):
    labels = {
        "portrait": "portrait / selfie-like character image",
        "daily_object": "everyday object or hand-side detail",
        "scenery": "scenery and place atmosphere",
        "mood_snapshot": "emotional life snapshot",
    }
    return labels.get(scene_type, "emotional life snapshot")


def _reference_prompt_note(reference_policy):
    refs = REFERENCE_POLICIES.get(reference_policy, [])
    if not refs:
        return "本次不需要外部参考图，请保持画面自身一致。"
    labels = []
    if "casual" in refs:
        labels.append("芳乃常服与角色设计")
    if "miko" in refs:
        labels.append("芳乃巫女服与角色设计")
    if "shrine" in refs:
        labels.append("穗织神社环境")
    return (
        "请参考提供的图片来保持"
        + "、".join(labels)
        + "的一致性，但不要照搬参考图的三视图排版或原始构图。"
    )


def _reference_prompt_note_en(reference_policy):
    refs = REFERENCE_POLICIES.get(reference_policy, [])
    if not refs:
        return "No external reference image is required; keep the scene internally consistent."
    labels = []
    if "casual" in refs:
        labels.append("Yoshino's casual outfit and character design")
    if "miko" in refs:
        labels.append("Yoshino's miko outfit and character design")
    if "shrine" in refs:
        labels.append("the Hoori shrine environment")
    return (
        "Use the provided reference image(s) to keep "
        + ", ".join(labels)
        + " consistent, but do not copy the three-view reference sheet layout or original composition."
    )


def _safe_game_time():
    try:
        return get_game_time()
    except Exception:
        return "", 0, 0, ""


def time_of_day_label(game_hour):
    try:
        return time_of_day(game_hour)
    except Exception:
        return ""


def _write_image_prompt_debug(
    *,
    call_id,
    source,
    mode,
    prompt,
    image_decision,
    reference_policy,
    reference_paths,
    prompt_cn="",
    result=None,
    error=None,
):
    if not PROMPT_DEBUG_LOG:
        return
    record = {
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "call_id": call_id,
        "attempt": 1,
        "endpoint": "image_prompt",
        "model": IMAGE_MODEL,
        "expect_json": False,
        "enable_thinking": False,
        "mode": mode,
        "source": source,
        "reference_policy": reference_policy,
        "references": [str(path) for path in reference_paths],
        "messages": [
            {
                "role": "system",
                "content": "Final image generation request assembled by media.image.jobs",
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "image_decision": image_decision or {},
                        "prompt": prompt,
                        "prompt_cn": prompt_cn,
                        "model": IMAGE_MODEL,
                        "size": IMAGE_SIZE,
                        "mode": mode,
                        "reference_policy": reference_policy,
                        "references": [str(path) for path in reference_paths],
                    },
                    ensure_ascii=False,
                ),
            },
        ],
        "raw_response": result if error is None else "",
    }
    if error is not None:
        record["error_type"] = type(error).__name__
        record["error"] = str(error)
    try:
        path = Path(DEBUG_PROMPT_DIR) / f"{datetime.now().strftime('%Y-%m-%d')}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        print(f"[Image prompt debug log error] {exc}")


def _fallback_subject(text):
    text = _clean_text(text, limit=80)
    if not text:
        return "the quiet moment Yoshino wants to share with Masomi"
    english = _to_image_english(text)
    if english and english != "the quiet moment Yoshino wants to share with Masomi":
        return english
    return "Yoshino's current everyday moment in Hoori"


def _caption_label(text):
    text = _clean_text(text, limit=24).strip("：:，,。.!！?？… ")
    if not text:
        return ""
    if re.search(r"[\u4e00-\u9fff]", text):
        return text
    if len(text) > 18:
        text = text[:18].rstrip()
    return text


def _current_task_title(ctx):
    task = getattr(ctx.engine, "current_task", None)
    if isinstance(task, dict):
        title = task.get("title")
        if title:
            return title
    return getattr(ctx.engine, "activity", "") or "日常生活中"


def _light_hint(source, task_title):
    text = f"{source}\n{task_title}"
    if "夜" in text or "天黑" in text or "晚上" in text:
        return "夜晚，灯笼和室内暖光，画面略暗但能辨认"
    if "夕阳" in text or "傍晚" in text:
        return "傍晚，夕光柔和"
    if "雨" in text:
        return "雨后湿润，光线柔和"
    return "自然光，生活感"


def _short_intent(*, user_text="", event_desc="", reply=""):
    text = reply or event_desc or user_text or "想把此刻分享给将臣大人"
    text = re.sub(r"\s+", " ", text).strip()
    text = text.replace("|||", " ")
    text = text.rstrip("。.!！?？… ")
    return text[:60] if text else "想把此刻分享给将臣大人"


def _extract_image_url(result):
    if not isinstance(result, dict):
        return ""
    data = result.get("data")
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            return first.get("url") or first.get("image_url") or ""
    return result.get("url") or ""


def _extract_b64(result):
    if not isinstance(result, dict):
        return ""
    data = result.get("data")
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            return first.get("b64_json") or first.get("base64") or ""
    return result.get("b64_json") or result.get("base64") or ""


def _download_image(api, image_url):
    path = _new_image_path()
    if image_url.startswith("/"):
        image_url = f"{api.root_url}{image_url}"
    return api.download(image_url, path)


def _save_b64_image(raw_b64):
    path = _new_image_path()
    payload = re.sub(r"^data:image/[^;]+;base64,", "", raw_b64.strip())
    os.makedirs(IMAGE_OUTPUT_DIR, exist_ok=True)
    path.write_bytes(base64.b64decode(payload))
    return path


def _new_image_path():
    os.makedirs(IMAGE_OUTPUT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return Path(IMAGE_OUTPUT_DIR) / f"yoshino_{stamp}.png"
