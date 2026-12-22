import random
import json
from engines.base import BaseShortsEngine, call_groq

class CreepyEngine(BaseShortsEngine):
    HOT_IDEAS = [
        "Night Walk Horror",
        "Abandoned Mental Hospital",
        "Scary Night Sounds",
        "Dead Grandma CCTV",
        "Cursed Village",
        "Died Twice True Story",
        "Ghost Number Plate",
        "Haunted Highway",
        "WhatsApp After Death",
        "House Ghost Caught",
        "Woke Up in Grave",
        "3:33 AM Challenge",
        "Haunted Hospital",
        "Lady in White Sari",
        "Mirror Ritual Gone Wrong"
    ]

    def __init__(self, **kwargs):
        super().__init__("creepy_story_telling", **kwargs)
        if not self.instructions.get("strategy_override"):
            self.strategy.update({"objective": "Dread, 20-40s COMPLETE STORY", "pacing": {"pause": 1.0, "v_freq": 3.5, "line_dur": (2.2, 3.0)}})
        
    def get_hook_query(self): 
        queries = self.instructions.get("hook_visual_queries")
        if queries:
            return random.choice(queries)
        return random.choice(["creepy ghost figure night", "scary abandoned well", "dark forest shadow entity"])
        
    DEFAULT_SCRIPT_PROMPT = (
        "Write the ENTIRE script in {language}. Create a crisp, punchy 20-40 second HORROR video script for: {topics}. "
        "Strictly follow this 3-part structure exactly, outputting exactly 6 or 7 segments in the JSON: "
        "1) Hook (segments 1-2): a terrifying negative statement, question, or warning. "
        "2) Content (middle segments): the core story or scary fact, expanded with enough detail to build dread and feel complete. "
        "3) Ending (final segment): a short scary question, twist, or call to action that fully closes the story. "
        "CRITICAL: Keep every segment punchy, but do NOT rush. No fluff, no repeated openings, no incomplete thought. "
        "Each segment must include at least one concrete visual noun (person, object, place) tied to the line. "
        "Do NOT use the title or topic as a standalone segment. "
        "Each segment must include a 'keyword' that is a 2-4 word visual search query tied to the segment text and HORROR niche. "
        "Avoid generic words and keep keywords specific to scary, paranormal, or dark settings. "
        "Here are examples of the EXACT tone and structure to emulate:\n"
        "Sample 1:\nHook: 'He sent this message... then disappeared forever.'\nContent: 'In 2016, a guy texted his girlfriend at 3:07 AM: He's standing behind me. She replied Who? No answer. Police found him dead in his locked room. No one else was there.'\nEnding: 'Would you reply? Comment 👇'\n"
        "Sample 2:\nHook: 'Never say Bloody Mary 3 times in front of a mirror at 3 AM.'\nContent: 'But if you do... she doesn't just appear. She shows you how you're going to die. Thousands of people reported seeing their own death after trying.'\nEnding: 'Have you tried? Tell me 😳'\n"
        "Sample 3:\nHook: 'There's a room so quiet you can hear your own organs working.'\nContent: 'It's called the anechoic chamber. After 30 minutes, people start hallucinating. One man lasted 45 minutes and begged to get out. Your brain needs noise to stay sane.'\nEnding: 'Would you enter? Yes or No?'\n"
        "Here are examples of highly clickable titles and descriptions in this niche to emulate (start title with emoji):\n"
        "Title: 😱 The Chennai Girl Who Never Came Back\n"
        "Description: Shocking true story. #Creepy #Horror"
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
        print(f"🔤 [CreepyEngine] Generating script | language={self.language} | script_language={self.script_language}")
        return self.generate_validated_packages(prompt, "CreepyEngine", system_message=sys_msg)
