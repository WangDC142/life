from dataclasses import dataclass, field
import threading


@dataclass
class AppContext:
    engine: object
    persona: str
    memory: dict
    last_diary_date: str = ""
    ai_lock: threading.Lock = field(default_factory=threading.Lock)
    image_lock: threading.Lock = field(default_factory=threading.Lock)
    vector_lock: threading.RLock = field(default_factory=threading.RLock)
    vector_memory: object = None
