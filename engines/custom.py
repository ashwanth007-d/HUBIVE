import random
from engines.base import BaseShortsEngine
from backend.storage import custom_niche_to_slug, validate_custom_niche_name

class CustomEngine(BaseShortsEngine):
    def __init__(self, custom_niche_name, **kwargs):
        validated_name = validate_custom_niche_name(custom_niche_name)
        safe_slug = custom_niche_to_slug(validated_name)
        super().__init__(safe_slug, **kwargs)
        self.custom_niche_name = validated_name
        self.strategy.update({
            "objective": "General engagement, 20-40s PAYOFF", 
            "pacing": {"pause": 0.3, "v_freq": 3.5, "line_dur": (1.5, 2.2)}
        })
        
    def get_hook_query(self): 
        # For custom niche, use the niche name itself as a fallback visual query
        return f"{self.custom_niche_name} interesting"
        
    def generate_bulk_packages(self, topics):
        t = self.get_lang_timing()
        
        # topics[0] is the prompt/content provided by the user
        user_prompt = topics[0] if topics else ""
        
        script_prompt = (
            f"Write the ENTIRE script in {{language}}. Create a crisp, punchy 20-40 second video script for the niche '{self.custom_niche_name}'. "
            f"The specific topic/prompt for this video is: '{user_prompt}'. "
            "Strictly follow a 3-part structure exactly, outputting exactly 6 or 7 segments in the JSON: "
            "1) Hook (segments 1-2): A compelling opening that grabs attention immediately. "
            "2) Content (middle segments): The core value, trick, or story, expanded with enough detail to feel complete and satisfying. "
            "3) Ending (final segment): A short call to action or punchline that fully closes the idea. "
            "CRITICAL: Keep every segment punchy, but do NOT rush. No fluff, no repeated openings, no incomplete thought. "
            "Each segment must include at least one concrete visual noun (person, object, place) tied to the line. "
            "Do NOT use the title or topic as a standalone segment. "
            f"Each segment must include a 'keyword' that is a 2-4 word visual search query tied to the segment text and the '{self.custom_niche_name}' niche. "
            "Return JSON: {{\"videos\": [{{\"topic\": \"...\", \"title\": \"...\", "
            "\"description\": \"...\", \"segments\": [{{ \"text\": \"...\", \"keyword\": \"...\" }}]}}]}}"
        )
        
        prompt = (
            f"{script_prompt.format(language=self.script_language)} "
            f"IMPORTANT TIMING FOR {self.script_language.upper()}: The TOTAL script must be "
            f"between {t['total_min']} and {t['total_max']} words. This is calibrated for {self.script_language} "
            f"TTS speed to hit {t['target_seconds']}. Return exactly {t['segment_min']} or {t['segment_max']} segments, "
            f"and each segment must be substantial enough to carry the story. DO NOT exceed {t['total_max']} total words."
        )
        
        sys_msg = None
        if self.language != "en":
            sys_msg = (
                f"You are a video script writer. You MUST write ALL segment 'text' fields "
                f"EXCLUSIVELY in {self.script_language} language using its native script. "
                f"Never use English words in any segment text. Every word must be {self.script_language}. "
                f"CRITICAL: You MUST perfectly replicate the crisp, "
                f"punchy 3-part structure (Hook, Content, Ending) and high-retention tone in {self.script_language}. "
                f"Keep it punchy, complete, and long enough to naturally fill 20-40 seconds in {self.script_language}."
            )
            
        print(f"🔤 [CustomEngine - {self.custom_niche_name}] Generating script | language={self.language} | script_language={self.script_language}")
        return self.generate_validated_packages(prompt, "CustomEngine", system_message=sys_msg)
