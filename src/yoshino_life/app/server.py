import atexit

from flask import Flask

from src.yoshino_life.app.context import AppContext
from src.yoshino_life.app.routes import register_routes
from src.yoshino_life.life.engine import YoshinoEngine
from src.yoshino_life.memory.store import load_data
from src.yoshino_life.memory.vector import RuntimeVectorMemory
from src.yoshino_life.media.voice.service import voice_service
from src.yoshino_life.social.topics import load_social_cache, start_social_fetcher


app = Flask(__name__, static_folder=None)


@app.after_request
def add_cors_headers(response):
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return response


load_social_cache()
engine = YoshinoEngine()
persona, memory, last_self_memory_date = load_data(engine)
ctx = AppContext(engine=engine, persona=persona, memory=memory, last_self_memory_date=last_self_memory_date)
ctx.vector_memory = RuntimeVectorMemory(lock=ctx.vector_lock)
ctx.vector_memory.schedule_sync()
register_routes(app, ctx)


if __name__ == '__main__':
    start_social_fetcher()
    print("Yoshino life-engine server -> http://localhost:5000")
    print("Mode: event + emotion driven (not schedule-broadcast)")

    def shutdown_voice():
        voice_service.shutdown()

    atexit.register(shutdown_voice)
    try:
        if voice_service.start_tts_server():
            print("Voice TTS server -> http://127.0.0.1:9880")
    except Exception as exc:
        print(f"Voice TTS server failed to start: {exc}")

    try:
        app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
    finally:
        shutdown_voice()
