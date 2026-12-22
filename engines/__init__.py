from engines.base import BaseShortsEngine, call_groq, supabase, JobCancelledError
from engines.creepy import CreepyEngine
from engines.money import MoneyEngine
from engines.health import HealthEngine
from engines.custom import CustomEngine

class ShortsProductionEngine:
    def __new__(cls, niche, custom_niche_name=None, *args, **kwargs):
        n = niche.lower().replace(" ", "_")
        if n == "money": 
            return MoneyEngine(*args, **kwargs)
        if n == "creepy_story_telling" or n == "creepy": 
            return CreepyEngine(*args, **kwargs)
        if n == "healthy_foods" or n == "health": 
            return HealthEngine(*args, **kwargs)
        if n == "custom" and custom_niche_name:
            return CustomEngine(custom_niche_name, *args, **kwargs)
        return BaseShortsEngine(n, *args, **kwargs)

__all__ = [
    "BaseShortsEngine",
    "CreepyEngine",
    "MoneyEngine",
    "HealthEngine",
    "CustomEngine",
    "ShortsProductionEngine",
    "call_groq",
    "JobCancelledError",
    "supabase"
]
