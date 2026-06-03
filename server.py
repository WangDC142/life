from flask import Flask

from app_context import AppContext
from life_engine import YoshinoEngine
from memory_store import load_data
from memory_vector import RuntimeVectorMemory
from routes import register_routes
from social import load_social_cache, start_social_fetcher


app = Flask(__name__, static_folder='.')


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
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
