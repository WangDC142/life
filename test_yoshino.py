import json
import os
import re
import time
from datetime import datetime
from openai import OpenAI

# ================= 配置区 =================
API_KEY = "sk-0dd581f5188d476787db58ad1742ad03"
BASE_URL = "https://api.deepseek.com"
MODEL_NAME = "deepseek-v4-flash"  # 建议先用这个标准名，如果报错再换回你的v4-flash

PERSONA_FILE = "yoshino_persona.txt"
MEMORY_FILE = "yoshino_memory.json"
# ==========================================

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)


def load_data():
    with open(PERSONA_FILE, 'r', encoding='utf-8') as f:
        persona = f.read()
    if os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, 'r', encoding='utf-8') as f:
            memory = json.load(f)
    else:
        memory = {"stats": {"stress": 50, "energy": 60}, "summaries": []}
    return persona, memory


def save_data(stats, summaries):
    data = {
        "stats": stats,
        "summaries": summaries[-10:],
        "last_interaction": datetime.now().strftime("%Y-%m-%d %H:%M")
    }
    with open(MEMORY_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def robust_json_decode(text):
    """超级容错：处理 AI 经常乱丢的原始换行符和杂质"""
    try:
        # 1. 提取 {} 之间的内容
        start = text.find('{')
        end = text.rfind('}') + 1
        if start == -1 or end == 0:
            return None

        json_str = text[start:end]

        # 2. 【核心修复】AI 经常在 JSON 字符串里直接按回车，这会导致 json.loads 崩溃
        # 我们把字符串字段里的原始换行符替换成真正的 \n
        def fix_newlines(match):
            return match.group(0).replace('\n', '\\n').replace('\r', '\\r')

        # 匹配双引号包裹的文字内容
        json_str = re.sub(r'":\s*"(.*?)"', fix_newlines, json_str, flags=re.DOTALL)

        # 3. 移除多余的控制字符
        json_str = re.sub(r'[\x00-\x1F\x7F]', '', json_str)

        return json.loads(json_str)
    except Exception as e:
        # 如果还是失败，打印一下具体的 JSON 字符串方便排查
        # print(f"解析仍失败: {e}")
        return None


def get_yoshino_response(messages, expect_json=True):
    """改进版：只要第一次成功解析，就不再进行第二次尝试"""
    for attempt in range(2):
        try:
            # 强化提示
            temp_messages = messages.copy()
            if expect_json:
                temp_messages[-1] = {"role": temp_messages[-1]["role"],
                                     "content": temp_messages[-1]["content"] + " (请严格以JSON格式输出，不要有额外文字)"}

            response = client.chat.completions.create(
                model=MODEL_NAME,
                messages=temp_messages,
                timeout=30
            )
            content = response.choices[0].message.content

            if expect_json:
                res = robust_json_decode(content)
                if res:
                    return res  # 成功就直接返回，不走第二次循环
                else:
                    # 只有解析彻底失败才打印 DEBUG
                    if attempt == 0:
                        print(f"\n[系统] 正在尝试修复解析 (第一次尝试)...")
            else:
                return content
        except Exception as e:
            if attempt == 1:
                print(f"\n[API错误] 连接失败: {e}")
            time.sleep(1)

    return None


# --- 主逻辑 ---

persona, memory = load_data()
stats = memory["stats"]
summaries_text = "\n".join(memory["summaries"])
current_time = datetime.now().strftime("%H:%M")

system_prompt = f"""
{persona}
【记忆】: {summaries_text}
【当前状态】: 时间 {current_time}, 压力 {stats['stress']}, 疲劳 {stats['energy']}
要求: 必须以JSON格式回复，包含 new_stress, new_energy, inner_monologue, will_message_user, message_to_user。
"""

messages = [{"role": "system", "content": system_prompt}]
session_history = []

print(f"\n--- 唤醒芳乃 (时间: {current_time}) ---")
res = get_yoshino_response(messages + [{"role": "user", "content": "（推演当前状态）"}])

if not res:
    res = {"new_stress": 50, "new_energy": 50, "inner_monologue": "...", "message_to_user": "将臣大人，您回来了。"}

stats["stress"] = res.get("new_stress", stats["stress"])
stats["energy"] = res.get("new_energy", stats["energy"])
print(f"📊 压力: {stats['stress']} | 疲劳: {stats['energy']}")
print(f"💭 内心: {res.get('inner_monologue', '')}")
print(f"🌸 芳乃: {res.get('message_to_user', '')}\n")
messages.append({"role": "assistant", "content": res.get("message_to_user", "")})

# 循环
try:
    while True:
        user_msg = input("【你】: ")
        if user_msg.lower() in ['q', '退出']: break

        session_history.append({"role": "user", "content": user_msg})
        messages.append({"role": "user", "content": user_msg})

        res = get_yoshino_response(messages)

        if not res:
            print("🌸 芳乃: （信号好像断了...）")
            continue

        stats["stress"] = res.get("new_stress", stats["stress"])
        stats["energy"] = res.get("new_energy", stats["energy"])
        reply = res.get("message_to_user", "...")

        print(f"\n💭 内心: {res.get('inner_monologue', '')}")
        print(f"🌸 芳乃: {reply}\n")

        messages.append({"role": "assistant", "content": reply})
        session_history.append({"role": "assistant", "content": reply})

except KeyboardInterrupt:
    pass

# 总结
if session_history:
    print("\n[系统] 正在整理思绪...")
    summary_messages = [
        {"role": "system", "content": "你现在是朝武芳乃。用中文写一段50字以内的日记，不要JSON。"},
        {"role": "user", "content": f"对话摘要: {str(session_history[-3:])}"}
    ]
    diary = get_yoshino_response(summary_messages, expect_json=False)
    if diary:
        date_str = datetime.now().strftime("%m月%d日 %H:%M")
        memory["summaries"].append(f"{date_str}：{diary.strip()}")
        save_data(stats, memory["summaries"])
        print(f"📖 日记：{diary}\n💾 存档成功。")