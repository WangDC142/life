"""Application configuration constants."""

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
WEB_DIR = PROJECT_ROOT / "web"
DATA_DIR = PROJECT_ROOT / "data"
ASSETS_DIR = PROJECT_ROOT / "assets"
OUTPUT_DIR = PROJECT_ROOT / "output"
INTEGRATIONS_DIR = PROJECT_ROOT / "integrations"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
DEBUG_DIR = OUTPUT_DIR / "debug"
DEBUG_PROMPT_DIR = DEBUG_DIR / "prompts"

API_KEY = "sk-ed5d11b2d3fb4ddcb7acdf46eb3b41f8"
BASE_URL = "https://api.deepseek.com"
MODEL_NAME = "deepseek-v4-pro"
PROMPT_DEBUG_LOG = True

PERSONA_FILE = str(ASSETS_DIR / "persona" / "yoshino_persona.txt")
MEMORY_DIR = str(DATA_DIR / "memory")
MEMORY_FILE = str(Path(MEMORY_DIR) / "yoshino_memory.json")
MEMORY_PROFILE_FILE = "profile.json"
MEMORY_CONVERSATION_FILE = "conversation.json"
MEMORY_LIFE_FILE = "life.json"
MEMORY_DELIVERY_FILE = "delivery.json"
VECTOR_MEMORY_DIR = str(Path(MEMORY_DIR) / "qdrant")
VECTOR_MEMORY_COLLECTION = "yoshino_memory_experiment"
EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"
VECTOR_MEMORY_ENABLED = True
VECTOR_MEMORY_MAX_RESULTS = 5
VECTOR_MEMORY_MIN_SCORE = 0.56
VECTOR_MEMORY_MAX_ITEM_CHARS = 180
VECTOR_MEMORY_MAX_PROMPT_CHARS = 650
VISION_API_KEY = "sk-mrc9my4gANg4NiObGVcs8gS2pjjmgoFK2ZF5OQo55lRpppKX"
VISION_BASE_URL = "https://api.moonshot.cn/v1"
VISION_MODEL = "moonshot-v1-8k-vision-preview"
IMAGE_API_BASE_URL = "http://localhost:8000"
IMAGE_API_KEY = "chatgpt2api"
IMAGE_MODEL = "gpt-image-2"
IMAGE_PUBLIC_PATH = "generated_images"
IMAGE_OUTPUT_DIR = str(OUTPUT_DIR / IMAGE_PUBLIC_PATH)
IMAGE_SIZE = "1024x1024"
IMAGE_TIMEOUT = 120
SOCIAL_CACHE_FILE = str(DATA_DIR / "social_cache.json")
SOCIAL_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0"
}
WEIBO_COOKIE = "XSRF-TOKEN=8f2ToQhEGA_ICHIP7m_ANhBA; SCF=Aju7Gd_3bzzJ8R-d4KjEGSwUXk7uOT_A4Un0gJzwWomYa_fX26thybfyqa7S4w-ceSgwn0TQ6thcC6b6TwHn4Xw.; SUB=_2A25HATiuDeRhGeFK7VYZ9ivLwz-IHXVkfzRmrDV8PUNbmtANLWr-kW9NQvGzD2ftv1zi3QmgqlOnCuPTKxtWFdQ0; SUBP=0033WrSXqPxfM725Ws9jqgMF55529P9D9WhdN3x_.0QCBfkRufif93kr5JpX5KzhUgL.FoMXSoBRSo-N1he2dJLoIpRLxKML12-L12zLxK.L1h2L1KeLxK-L1hqLBoilPcYt; WBPSESS=q93jtNaJV_9UuQMNTwgngvSGqG0LinAx5d1jglp_TbwgNnAn8cUKEl_LwbudobsTJS8Qx8q4isYEJQrBQorXTZTEQ2ip93y_wE3oLKACYcIAIWSM2ky28TfbPpZsnzngkYvLJBtMCwgJcM2Q0ObEYg=="

VOICE_ENABLED = True
VOICE_ASR_PROVIDER = "vosk"
VOICE_PACKAGE_ROOT = str(INTEGRATIONS_DIR / "yuyin")
VOICE_VOSK_MODEL_PATH = str(INTEGRATIONS_DIR / "yuyin" / "model" / "vosk-model-small-cn-0.22")
VOICE_TTS_PROVIDER = "gpt-sovits"
VOICE_TTS_SERVER_URL = "http://127.0.0.1:9880/"
VOICE_TTS_WORK_PATH = str(INTEGRATIONS_DIR / "gpt_sovits")
VOICE_TTS_CONDA_ENV = "life-gpt-sovits"
VOICE_TTS_PYTHON_EXE = r"D:\anaconda3\envs\life-gpt-sovits\python.exe"
VOICE_TTS_AUTO_START = True
VOICE_REF_DIR = str(ASSETS_DIR / "voice_refs")
VOICE_REF_AUDIO_PATH = str(Path(VOICE_REF_DIR) / "nat003_040.wav")
VOICE_REF_TEXT = "ワタシもコーヒーはちょっと……。頑張れば、飲めなくはないんだけど……"
VOICE_REF_LANG = "ja"
VOICE_TEXT_LANG = "zh"
VOICE_SETTINGS_FILE = str(Path(MEMORY_DIR) / "voice_settings.json")
VOICE_CACHE_DIR = str(OUTPUT_DIR / "generated_voice")
VOICE_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
