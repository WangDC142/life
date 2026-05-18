"""Quick test: Kimi Vision API for image description"""
from openai import OpenAI

API_KEY = "sk-mrc9my4gANg4NiObGVcs8gS2pjjmgoFK2ZF5OQo55lRpppKX"

BASE_URLS = ["https://api.moonshot.cn/v1", "https://api.moonshot.ai/v1"]
MODELS = ["moonshot-v1-8k-vision-preview", "moonshot-v1-vision-preview", "kimi-k2.5"]
TINY_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

for base_url in BASE_URLS:
    for model in MODELS:
        try:
            client = OpenAI(api_key=API_KEY, base_url=base_url)
            print(f"Testing {base_url} / {model} ... ", end="")
            resp = client.chat.completions.create(
                model=model,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{TINY_PNG}"}},
                        {"type": "text", "text": "Describe this image in one short Chinese sentence."}
                    ]
                }],
                max_tokens=128,
            )
            text = resp.choices[0].message.content
            print(f"OK -> {text[:80]}")
        except Exception as e:
            print(f"FAIL: {e}")
