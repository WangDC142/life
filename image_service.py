import base64
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from config import (
    IMAGE_API_BASE_URL,
    IMAGE_API_KEY,
    IMAGE_MODEL,
    IMAGE_OUTPUT_DIR,
    IMAGE_SIZE,
    IMAGE_TIMEOUT,
)
from imageapi import ImageAPI, ImageAPIError


PHOTO_REQUEST_PATTERNS = [
    "想看",
    "看看",
    "给我看",
    "拍给我",
    "拍一张",
    "发张",
    "发一张",
    "照片",
    "图片",
]

PHOTO_SUBJECT_PATTERNS = [
    "作业",
    "草稿",
    "字迹",
    "笔记",
    "怎么写",
    "写得",
    "写的",
    "课本",
    "书桌",
    "本子",
    "绣球花",
    "花",
    "神社",
    "庭院",
    "台阶",
    "巫女服",
    "神乐",
    "夕阳",
    "天空",
    "雨",
    "雨后",
    "晴天",
    "穗织",
    "学校",
    "教室",
]

PROACTIVE_PHOTO_PATTERNS = [
    "绣球花",
    "神社",
    "庭院",
    "巫女服",
    "神乐",
    "夕阳",
    "天空",
    "雨后",
    "晴天",
]

REFUSAL_PATTERNS = ["没办法", "不能", "不方便", "下次", "改天"]


def wants_photo(user_text):
    text = user_text or ""
    return any(p in text for p in PHOTO_REQUEST_PATTERNS) and any(p in text for p in PHOTO_SUBJECT_PATTERNS)


def proactive_event_wants_photo(event_desc, ai_prompt):
    text = f"{event_desc or ''}\n{ai_prompt or ''}"
    return any(p in text for p in PROACTIVE_PHOTO_PATTERNS)


def reply_allows_photo(reply):
    text = reply or ""
    return not any(p in text for p in REFUSAL_PATTERNS)


def build_photo_caption(user_text="", event_desc="", reply=""):
    for source in (user_text or "", event_desc or "", reply or ""):
        subject = _caption_subject(source)
        if subject:
            return f"发送了一张照片：{subject}"
    return "发送了一张生活照片"


def generate_yoshino_photo(ctx, *, user_text="", event_desc="", reply=""):
    """Generate a lightweight local photo URL for Yoshino-side messages."""
    prompt = _build_image_prompt(ctx, user_text=user_text, event_desc=event_desc, reply=reply)
    api = ImageAPI(IMAGE_API_BASE_URL, IMAGE_API_KEY, timeout=IMAGE_TIMEOUT)
    result = api.generate(prompt, model=IMAGE_MODEL, size=IMAGE_SIZE, response_format="url")
    image_url = _extract_image_url(result)
    if not image_url:
        b64 = _extract_b64(result)
        if not b64:
            raise ImageAPIError("Image API returned no image URL or b64 data", payload=result)
        path = _save_b64_image(b64)
    else:
        path = _download_image(api, image_url)
    return {
        "image": f"/{IMAGE_OUTPUT_DIR}/{path.name}",
        "media_type": "image",
        "caption": build_photo_caption(user_text=user_text, event_desc=event_desc, reply=reply),
    }


def submit_yoshino_photo_task(ctx, *, source, turn_id="", user_text="", event_desc="", reply=""):
    """Submit an async Yoshino photo task and return local job metadata."""
    prompt = _build_image_prompt(ctx, user_text=user_text, event_desc=event_desc, reply=reply)
    caption = build_photo_caption(user_text=user_text, event_desc=event_desc, reply=reply)
    job_id = f"img_{uuid.uuid4().hex[:16]}"
    api = ImageAPI(IMAGE_API_BASE_URL, IMAGE_API_KEY, timeout=IMAGE_TIMEOUT)
    result = api.create_generation_task(job_id, prompt, model=IMAGE_MODEL, size=IMAGE_SIZE)
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "id": job_id,
        "task_id": str(result.get("id") or job_id) if isinstance(result, dict) else job_id,
        "source": source or "chat",
        "turn_id": turn_id or "",
        "caption": caption,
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
                image = f"/{IMAGE_OUTPUT_DIR}/{path.name}"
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


def _build_image_prompt(ctx, *, user_text="", event_desc="", reply=""):
    ctx.engine.ensure_daily_plan()
    ctx.engine._select_current_task()
    weather = ctx.engine.weather_engine.current
    task_title = _current_task_title(ctx)
    source = "\n".join([user_text or "", event_desc or "", reply or "", task_title])
    subject = _infer_subject(source)
    light = _light_hint(source, task_title)
    intent = _short_intent(user_text=user_text, event_desc=event_desc, reply=reply)
    return (
        "Japanese visual novel CG style, anime world slice-of-life snapshot. "
        "This should feel like a casual photo Yoshino Asatake takes in Hoori and sends to her lover, "
        "but rendered as a clean 2D anime / romance visual novel scene, not a real-world photograph. "
        f"Main subject: {_to_image_english(subject)}. "
        f"Setting: Hoori shrine town, weather: {_to_image_english(str(weather))}, light and mood: {_to_image_english(light)}. "
        f"Current life context: {_to_image_english(task_title)}. "
        f"Emotional intent of the photo: {_to_image_english(intent)}. "
        "Use transparent spring colors, clean line art, soft lighting, gentle everyday composition, "
        "like a dating visual novel background CG or event CG. "
        "Shrine buildings, wooden corridors, stone steps, courtyards, classrooms, notebooks, flowers, "
        "and small traces of daily life are welcome when relevant. "
        "No photorealistic human, no 3D render, no western cartoon style, no poster design. "
        "No readable text, no watermark, no chat UI, no AI artifacts."
    )


def _to_image_english(text):
    """Keep the image API prompt mostly ASCII to avoid shell/API charset pitfalls."""
    text = str(text or "")
    replacements = [
        ("摊开的作业本和古文笔记，旁边有笔，字迹自然但不要清晰可读", "an open homework notebook and classical literature notes, a pen nearby, natural handwriting but not readable"),
        ("雨后神社庭院角落的绣球花，花瓣带着水珠", "hydrangeas in a shrine courtyard corner after rain, petals dotted with water drops"),
        ("晾在神社院子里的巫女服，被阳光晒得干净柔软", "a miko outfit drying in the shrine courtyard, clean and soft in sunlight"),
        ("神社练舞处的一角，能看出刚练过神乐舞的安静痕迹", "a quiet shrine practice corner with subtle traces of kagura dance practice"),
        ("穗织傍晚的天空与神社屋檐，夕光柔和", "the evening sky over Hoori and a shrine roof edge, soft sunset light"),
        ("雨后初晴的神社庭院，石阶微湿，空气清亮", "a shrine courtyard just after rain, damp stone steps and clear air"),
        ("放学前后的教室窗边，光线安静", "a quiet classroom window around after-school time"),
        ("穗织神社庭院与石阶，安静而真实", "Hoori shrine courtyard and stone steps, quiet and lived-in"),
        ("穗织日常生活中的一处安静风景", "a quiet everyday scene in Hoori"),
        ("写作业和整理笔记", "doing homework and organizing notes"),
        ("在学校上课", "attending class at school"),
        ("下午课程和社团", "afternoon classes and club activities"),
        ("放学回神社", "walking back to the shrine after school"),
        ("练习神乐舞", "practicing kagura dance"),
        ("清扫神社", "cleaning the shrine grounds"),
        ("吃晚饭", "having dinner"),
        ("洗澡", "taking a bath"),
        ("看恋爱小说", "reading a romance novel"),
        ("就寝中", "sleeping"),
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
    text = text.replace("将臣大人", "Masomi")
    text = text.replace("芳乃", "Yoshino")
    text = text.replace("穗织", "Hoori")
    text = text.replace("神社", "shrine")
    text = text.replace("庭院", "courtyard")
    text = text.replace("绣球花", "hydrangeas")
    text = text.replace("巫女服", "miko outfit")
    text = text.replace("神乐舞", "kagura dance")
    text = text.replace("作业", "homework")
    text = text.replace("笔记", "notes")
    text = text.replace("照片", "photo")
    if re.search(r"[\u4e00-\u9fff]", text):
        ascii_text = re.sub(r"[^\x20-\x7E]+", " ", text)
        ascii_text = re.sub(r"\s+", " ", ascii_text).strip(" .,;:!?")
        return ascii_text if len(ascii_text) >= 8 else "she wants to share this quiet everyday moment with Masomi"
    return text


def _infer_subject(text):
    if any(word in text for word in ("作业", "草稿", "字迹", "笔记", "怎么写", "写得", "写的", "课本", "书桌", "本子")):
        return "摊开的作业本和古文笔记，旁边有笔，字迹自然但不要清晰可读"
    if "神社" in text or "庭院" in text or "台阶" in text:
        return "穗织神社庭院与石阶，安静而真实"
    if "绣球花" in text:
        return "雨后神社庭院角落的绣球花，花瓣带着水珠"
    if "巫女服" in text:
        return "晾在神社院子里的巫女服，被阳光晒得干净柔软"
    if "神乐" in text:
        return "神社练舞处的一角，能看出刚练过神乐舞的安静痕迹"
    if "夕阳" in text or "天空" in text:
        return "穗织傍晚的天空与神社屋檐，夕光柔和"
    if "雨" in text or "晴天" in text or "雨后" in text:
        return "雨后初晴的神社庭院，石阶微湿，空气清亮"
    if "学校" in text or "教室" in text:
        return "放学前后的教室窗边，光线安静"
    return "穗织日常生活中的一处安静风景"


def _caption_subject(text):
    if not text:
        return ""
    priority = [
        ("作业", "作业"),
        ("草稿", "作业"),
        ("笔记", "笔记"),
        ("怎么写", "作业"),
        ("写得", "作业"),
        ("写的", "作业"),
        ("神社", "神社"),
        ("庭院", "庭院"),
        ("台阶", "庭院"),
        ("巫女服", "巫女服"),
        ("神乐", "神乐舞"),
        ("夕阳", "天空"),
        ("天空", "天空"),
        ("绣球花", "绣球花"),
        ("花", "花"),
    ]
    for needle, label in priority:
        if needle in text:
            return label
    return ""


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
