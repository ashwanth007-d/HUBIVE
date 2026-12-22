import random
import json
from engines.base import BaseShortsEngine, call_groq

class HealthEngine(BaseShortsEngine):
    HOT_IDEAS = [
        "15kg Weight Loss No Gym",
        "Night Drink Belly Fat",
        "Tamil Foods to Avoid",
        "Hair Fall Cure Naturally",
        "10 Min Morning Energy",
        "Glowing Skin Morning Drink",
        "Thyroid Fixed Naturally",
        "Energy Killing Foods",
        "Diabetes Home Remedies",
        "PCOS/PCOD Reversal",
        "Best Hair Growth Oil",
        "30 Days Belly Fat Loss",
        "Lower BP Naturally",
        "Clear Skin Secret Drink",
        "Better Sleep Hacks"
    ]

    def __init__(self, **kwargs):
        super().__init__("healthy_foods", **kwargs)
        if not self.instructions.get("strategy_override"):
            self.strategy.update({"objective": "Nutrition, 20-40s COMPLETE VALUE", "pacing": {"pause": 0.3, "v_freq": 3.5, "line_dur": (1.8, 2.5)}})
        
    def get_hook_query(self): 
        queries = self.instructions.get("hook_visual_queries")
        if queries:
            return random.choice(queries)
        return random.choice(["healthy meal prep", "fresh vegetables cooking", "fitness workout"])
        
    DEFAULT_SCRIPT_PROMPT = (
        "Write the ENTIRE script in {language}. Create a crisp, punchy 20-40 second HEALTH video script for: {topics}. "
        "Strictly follow this 3-part structure exactly, outputting exactly 6 or 7 segments in the JSON: "
        "1) Hook (segments 1-2): a scary negative health hook or powerful promise. "
        "2) Content (middle segments): the core health tip, diet fix, or trick, expanded with enough detail to feel complete and useful. "
        "3) Ending (final segment): a short call to action or final payoff. "
        "CRITICAL: Keep every segment punchy, but do NOT rush. No fluff, no repeated openings, no incomplete thought. "
        "Each segment must include at least one concrete visual noun (person, object, place) tied to the line. "
        "Do NOT use the title or topic as a standalone segment. "
        "Each segment must include a 'keyword' that is a 2-4 word visual search query tied to the segment text and HEALTH niche. "
        "Avoid generic words and keep keywords specific to nutrition, fitness, or wellness. "
        "Here are examples of the EXACT tone and structure to emulate:\n"
        "Sample 1:\nHook: 'Do this 60-second trick before bed = deep sleep tonight.'\nContent: 'Lie down. Take 4-second inhale -> Hold 4 seconds -> 6-second exhale. Repeat 6 times. This lowers your heart rate and calms your nervous system instantly.'\nEnding: 'Try tonight and tell me tomorrow'\n"
        "Sample 2:\nHook: 'If you have belly fat, stop eating this immediately.'\nContent: 'Refined sugar and maida (white flour). They spike insulin and store fat around your stomach. Replace with protein + fiber and watch your belly shrink in 2-3 weeks.'\nEnding: 'Save this reminder ✅'\n"
        "Sample 3:\nHook: 'Feeling sleepy every 3 PM? Do this instead of coffee.'\nContent: 'Eat 10-12 almonds + one boiled egg around 2:30 PM. The healthy fat + protein gives steady energy for 4-5 hours without crash. Way better than sugar crash from chai/biscuits.'\nEnding: 'Try this and thank me later'\n"
        "Here are examples of highly clickable titles and descriptions in this niche to emulate (start title with emoji):\n"
        "Title: 🔥 I Lost 15 kg in 90 Days Without Gym 🏠\n"
        "Description: South Indian diet plan + full results. #WeightLoss #FatLoss"
    )

    def generate_bulk_packages(self, topics):
        t = self.get_lang_timing()
        script_prompt = self.instructions.get("script_prompt") or self.DEFAULT_SCRIPT_PROMPT
        prompt = (
            f"{script_prompt.format(topics=topics, language=self.script_language)} "
            f"IMPORTANT TIMING FOR {self.script_language.upper()}: The TOTAL script must be "
            f"between {t['total_min']} and {t['total_max']} words. This is calibrated for {self.script_language} "
            f"TTS speed to hit {t['target_seconds']}. Return exactly {t['segment_min']} or {t['segment_max']} segments, "
            f"and each segment must be substantial enough to carry the story. DO NOT exceed {t['total_max']} total words. "
            f"Return JSON: {{\"videos\": [{{\"topic\": \"...\", \"title\": \"...\", "
            f"\"description\": \"...\", \"segments\": [{{ \"text\": \"...\", \"keyword\": \"...\" }}]}}]}}"
        )
        sys_msg = None
        if self.language != "en":
            sys_msg = (
                f"You are a video script writer. You MUST write ALL segment 'text' fields "
                f"EXCLUSIVELY in {self.script_language} language using its native script. "
                f"Never use English words in any segment text. Every word must be {self.script_language}. "
                f"CRITICAL: Even though the examples are in English, you MUST perfectly replicate the crisp, "
                f"punchy 3-part structure (Hook, Content, Ending) and high-retention tone in {self.script_language}. "
                f"Keep it punchy, complete, and long enough to naturally fill 20-40 seconds in {self.script_language}."
            )
        print(f"🔤 [HealthEngine] Generating script | language={self.language} | script_language={self.script_language}")
        return self.generate_validated_packages(prompt, "HealthEngine", system_message=sys_msg)
