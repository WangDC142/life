import json
import os
import re
import time
import uuid
from datetime import datetime

from openai import OpenAI

from src.yoshino_life.config import (
    API_KEY,
    BASE_URL,
    DEBUG_PROMPT_DIR,
    MODEL_NAME,
    PROMPT_DEBUG_LOG,
    VISION_API_KEY,
    VISION_BASE_URL,
    VISION_MODEL,
)

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
vision_client = OpenAI(api_key=VISION_API_KEY, base_url=VISION_BASE_URL)


def _prompt_debug_path():
    day = datetime.now().strftime("%Y-%m-%d")
    return os.path.join(DEBUG_PROMPT_DIR, f"{day}.jsonl")


def _write_prompt_debug(record):
    if not PROMPT_DEBUG_LOG:
        return
    try:
        path = _prompt_debug_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"[Prompt debug log error] {e}")

def robust_json_decode(text):
    try:
        start = text.find('{')
        end = text.rfind('}') + 1
        if start == -1 or end == 0:
            return None
        json_str = text[start:end]

        def fix_newlines(match):
            return match.group(0).replace('\n', '\\n').replace('\r', '\\r')

        json_str = re.sub(r'":\s*"(.*?)"', fix_newlines, json_str, flags=re.DOTALL)
        json_str = re.sub(r'[\x00-\x1F\x7F]', '', json_str)
        return json.loads(json_str)
    except Exception:
        return None


def describe_media(base64_data, media_type="image"):
    """调 Kimi 视觉模型，返回图片/视频的中文描述。失败返回空字符串。"""
    if not base64_data or not base64_data.strip():
        return ""
    b64 = base64_data.strip()
    # 去掉 data:xxx;base64, 前缀，保留 MIME 信息
    mime = "image/jpeg"
    if "," in b64 and b64.startswith("data:"):
        header, b64 = b64.split(",", 1)
        mime = header.split(":")[1].split(";")[0] if ":" in header else mime

    is_video = (media_type == "video" or mime.startswith("video/"))

    content_type = "video_url" if is_video else "image_url"
    data_prefix = f"data:{mime};base64," if is_video else f"data:image/jpeg;base64,"

    prompt_text = (
        "请用中文详细描述这段视频的内容，包括场景、人物、动作、氛围和值得注意的细节。80-150字，自然口语化。"
        if is_video else
        "请用中文描述这张照片的内容。包括场景、人物（如果有）、氛围、光线、值得注意的细节。80-150字，自然口语化，不要评价照片质量。"
    )

    try:
        resp = vision_client.chat.completions.create(
            model=VISION_MODEL,
            messages=[{
                "role": "user",
                "content": [
                    {"type": content_type, content_type: {"url": f"{data_prefix}{b64}"}},
                    {"type": "text", "text": prompt_text}
                ]
            }],
            max_tokens=256,
            temperature=0.5,
        )
        text = resp.choices[0].message.content
        return text.strip() if text else ""
    except Exception as e:
        print(f"[Vision API error] {e}")
        return ""


def call_ai(messages, expect_json=True, enable_thinking=True, endpoint="chat", attempts=None, timeout=30):
    call_id = str(uuid.uuid4())
    if attempts is None:
        attempts = 2
    attempts = max(1, int(attempts))
    for attempt in range(attempts):
        temp_messages = messages.copy()
        if expect_json:
            temp_messages[-1] = {
                "role": temp_messages[-1]["role"],
                "content": temp_messages[-1]["content"] + " (请严格以JSON格式输出，不要有额外文字)"
            }
        debug_record = {
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "call_id": call_id,
            "attempt": attempt + 1,
            "endpoint": endpoint,
            "model": MODEL_NAME,
            "expect_json": expect_json,
            "enable_thinking": enable_thinking,
            "messages": temp_messages,
        }
        try:
            kwargs = dict(model=MODEL_NAME, messages=temp_messages, timeout=timeout)
            if enable_thinking:
                kwargs["extra_body"] = {"thinking": {"type": "enabled"}}

            response = client.chat.completions.create(**kwargs)
            content = response.choices[0].message.content
            debug_record["raw_response"] = content

            if expect_json:
                res = robust_json_decode(content)
                if res:
                    debug_record["parsed_json"] = True
                    _write_prompt_debug(debug_record)
                    return res
                debug_record["parsed_json"] = False
                debug_record["parse_error"] = "robust_json_decode returned None"
                _write_prompt_debug(debug_record)
            else:
                _write_prompt_debug(debug_record)
                return content
        except Exception as e:
            debug_record["error_type"] = type(e).__name__
            debug_record["error"] = str(e)
            _write_prompt_debug(debug_record)
            if attempt == attempts - 1:
                print(f"[API错误] {e}")
            time.sleep(1)
    return None
