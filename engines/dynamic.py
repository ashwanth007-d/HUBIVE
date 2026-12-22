import random
import json
from engines.base import BaseShortsEngine, call_groq


class DynamicEngine(BaseShortsEngine):
    def __init__(self, tmpl):
        niche = tmpl["niche"]
        super().__init__(niche)
        self.tmpl = tmpl
        self.hashtags[niche] = tmpl.get("hashtags") or []
        self.styles[niche] = {"color": (255, 255, 255), "music": "default_music.mp3"}
        self.style = self.styles[niche]

    def get_hook_query(self):
        queries = self.tmpl.get("hook_visual_queries") or []
        return random.choice(queries) if queries else "cinematic atmosphere"

    def generate_bulk_packages(self, topics):
        prompt_tpl = self.tmpl.get("script_prompt") or ""
        segments = self.tmpl.get("segments", 7)
        try:
            base = prompt_tpl.format(topics=topics, segments=segments)
        except (KeyError, IndexError):
            base = prompt_tpl.replace("{topics}", str(topics))
        prompt = (
            f"{base} Return JSON: {{\"videos\": [{{\"topic\": \"...\", \"title\": \"...\", "
            f"\"description\": \"...\", \"segments\": [{{\"text\": \"...\", \"keyword\": \"...\"}}]}}]}}"
        )
        res = call_groq(prompt)
        try:
            return json.loads(res)["videos"]
        except Exception:
            return None
