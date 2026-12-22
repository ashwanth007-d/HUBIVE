import sys
import os
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engines.base import supabase
from engines.money import MoneyEngine
from engines.creepy import CreepyEngine
from engines.health import HealthEngine
from engines.dynamic import DynamicEngine

_NICHE_MAP = {
    "money": MoneyEngine,
    "healthy_foods": HealthEngine,
    "creepy_story_telling": CreepyEngine,
}

_TEMPLATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates.json")


def _load_custom_template(niche: str):
    try:
        with open(_TEMPLATES_FILE) as f:
            templates = json.load(f)
        return next((t for t in templates if t["niche"] == niche and not t.get("is_builtin")), None)
    except Exception:
        return None


class ShortsProductionEngine:
    def __init__(self, niche: str):
        engine_cls = _NICHE_MAP.get(niche)
        if engine_cls:
            self.engine = engine_cls()
        else:
            tmpl = _load_custom_template(niche)
            if not tmpl:
                raise ValueError(f"Unknown niche: {niche}. Available: {list(_NICHE_MAP)}")
            self.engine = DynamicEngine(tmpl)

    def run_n8n_batch(self, count: int = 1, user_id: str = None):
        for _ in range(count):
            topic = self.engine.generate_single_topic()
            self.engine.run_single_video(topic, user_id=user_id)
