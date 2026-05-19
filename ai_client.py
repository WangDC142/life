import csv as _csv
import json
import os
import re
import time
from datetime import datetime

from openai import OpenAI

from config import (
    AI_LOG_FILE,
    AI_LOG_MAX,
    API_KEY,
    BASE_URL,
    MODEL_NAME,
    VISION_API_KEY,
    VISION_BASE_URL,
    VISION_MODEL,
)

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
vision_client = OpenAI(api_key=VISION_API_KEY, base_url=VISION_BASE_URL)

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


def _log_chat(ts, user_msg, image_desc, ai_reply):
    """追加一条对话记录到 CSV 日志（用户+AI 合为一行）"""
    try:
        file_exists = os.path.exists(AI_LOG_FILE)
        rows = []
        if file_exists:
            with open(AI_LOG_FILE, 'r', encoding='utf-8-sig', newline='') as f:
                reader = _csv.reader(f)
                header = next(reader, None)
                rows = list(reader)
        else:
            header = ["ts", "user_message", "image_description", "ai_reply"]

        # 转义换行符，保证每行是独立 CSV 行
        def escape(s):
            return s.replace('\n', '\\n').replace('\r', '\\r') if s else ""

        rows.append([ts, escape(user_msg), escape(image_desc), escape(ai_reply)])
        rows = rows[-AI_LOG_MAX:]

        with open(AI_LOG_FILE, 'w', encoding='utf-8-sig', newline='') as f:
            writer = _csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
    except Exception as e:
        print(f"[CSV log error] {e}")


def _log_event(endpoint, data):
    """追加非对话事件到 CSV 日志（compress/snapshot/poll）；chat 由 /api/chat 自己记"""
    if endpoint == "chat":
        return
    _log_chat(datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
              f"[{endpoint}]", "",
              data.get("text", data.get("message_to_user", str(data)[:200])))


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


def call_ai(messages, expect_json=True, enable_thinking=True, endpoint=""):
    for attempt in range(2):
        try:
            temp_messages = messages.copy()
            if expect_json:
                temp_messages[-1] = {
                    "role": temp_messages[-1]["role"],
                    "content": temp_messages[-1]["content"] + " (请严格以JSON格式输出，不要有额外文字)"
                }

            kwargs = dict(model=MODEL_NAME, messages=temp_messages, timeout=30)
            if enable_thinking:
                kwargs["extra_body"] = {"thinking": {"type": "enabled"}}

            response = client.chat.completions.create(**kwargs)
            content = response.choices[0].message.content

            if expect_json:
                res = robust_json_decode(content)
                if res:
                    _log_event(endpoint, res)
                    return res
            else:
                _log_event(endpoint, {"text": content})
                return content
        except Exception as e:
            if attempt == 1:
                print(f"[API错误] {e}")
            time.sleep(1)
    return None
