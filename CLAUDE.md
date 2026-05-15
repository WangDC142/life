# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Start the chat server (development)
cd D:\1sora\life && python server.py
# Serves on http://localhost:5000 — open index.html or visit localhost:5000

# Build Android APK (requires Android Studio + JDK 17)
cd D:\1sora\life\android-app\android && gradlew assembleDebug
# APK output: app/build/outputs/apk/debug/app-debug.apk

# Standalone CLI test (no server, different API key)
cd D:\1sora\life && python test_yoshino.py
```

## Architecture

```
D:\1sora\life\           ← Project root
├── server.py            ← Flask backend (single file, ~850 lines)
├── index.html           ← Chat UI (single file, ~680 lines)
├── yoshino_persona.txt  ← Character system prompt (~260 lines)
├── yoshino_memory.json  ← Persisted state (stats, summaries, goals, facts)
├── social_cache.json    ← Weibo/Zhihu hot topic cache
├── test_yoshino.py      ← Standalone CLI chat (uses deepseek-v4-flash + different key)
└── android-app/         ← Capacitor Android wrapper
    └── android/         ← Android Studio project (gradle)
```

**Backend (`server.py`)** — Flask on port 5000, statically serves `index.html`. Uses `openai` library pointed at DeepSeek API (`deepseek-v4-pro`, thinking mode enabled via `extra_body={"thinking": {"type": "enabled"}}`). CORS enabled on all routes.

Core components:
- `YoshinoEngine` (line 206): Life simulation — stress, energy, mood, loneliness, activity scheduling, event generation
- `build_system_prompt()` (line 559): Assembles persona + memory summaries + daily memories + user_facts + inner_goals + social hot topics + time context into one prompt
- `call_ai()` (line 525): DeepSeek API call with retry, robust JSON extraction using `robust_json_decode()` (handles raw newlines in JSON strings)
- Memory system: `save_memory()` → summaries (~20), `compress_memories()` → daily_memories (~30), `add_user_fact()` → user_facts (~20, keyword dedup), `handle_goal_update()` → inner_goals (max 5)
- Social scraping (lines 31-163): Weibo hot search (20 items, needs cookie) + Zhihu hot list (10 items), shuffled to 30, detail fetched lazily on-demand, refreshed every 15 minutes in a background thread
- Time: `get_game_time()` returns real Beijing time — not simulated. D1, D2... are real calendar days since first chat.

API endpoints:
| Route | Method | Purpose |
|-------|--------|---------|
| `/` | GET | Serves index.html |
| `/api/init` | GET | First-load greeting, engine state sync |
| `/api/chat` | POST | User message → AI reply (8-field JSON) |
| `/api/poll` | GET | Life engine tick + proactive message check |
| `/api/state` | GET | Debug: full current state |

**Frontend (`index.html`)** — Single-page chat UI, phone-shaped (430px wide). Uses `localStorage` for message persistence. Message batching: 5s idle detection + 60s hard cap before sending. Multi-message display via `|||` separator (1500ms delay between bubbles). Polls `/api/poll` every 5s for proactive messages and state updates.

**Android APK** — Capacitor wrapper. `MainActivity.java` extends `BridgeActivity`, launches WebView directly to the Flask server URL (stored in SharedPreferences, configurable via AlertDialog on first launch or long-press back). Network security config allows cleartext for LAN IPs (10.x.x.x) and localhost. Package: `life.yoshino.app`.

## Memory model

```
yoshino_memory.json
├── stats: {stress, energy}       ← Engine-synced, AI sets values
├── summaries: ["date: text", ..] ← Last ~20 AI-generated conversation summaries
├── daily_memories: [{day, text}] ← Last ~30 compressed per-day summaries
├── user_facts: ["fact", ..]     ← Last ~20 facts about the user (keyword dedup)
├── inner_goals: [{goal, nature, since}] ← Max 5 long-term character goals
└── last_interaction: "datetime"  ← For time-gap calculation
```

## Character architecture

Character is cleanly separated from infrastructure — see the character-config skill (`C:\Users\14225\.claude\skills\character-config\SKILL.md`) for the full swap checklist. The persona file drives all AI behavior; `server.py` activity schedules, event pools, and initial values must align with the persona.

## Deploying to Android phone

1. Start server: `python server.py`
2. Find your LAN IP: `ipconfig` (look for `10.x.x.x` or `192.168.x.x`)
3. Build APK: `gradlew assembleDebug` in `android-app/android/`
4. Install APK on phone, enter `YOUR_IP:5000` when prompted
5. Phone and PC must be on same WiFi, Windows firewall must allow port 5000
