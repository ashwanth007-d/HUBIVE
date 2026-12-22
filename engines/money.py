import random
import json
from engines.base import BaseShortsEngine, call_groq

class MoneyEngine(BaseShortsEngine):
    HOT_IDEAS = [
        "₹500 to ₹1 Lakh Challenge",
        "Lazy Side Hustles 2026",
        "Savings Account Mistakes",
        "Instagram Reels Income",
        "Daily Paying Apps",
        "Stop Buying iPhone",
        "Zero to 1 Crore Plan",
        "Hidden Tax Saving Tricks",
        "Middle Class Investments",
        "Earn Without Job",
        "Credit Card Traps",
        "No Spending Challenge",
        "Monthly Saving Hacks",
        "YouTube Shorts Money",
        "Stock Market for Beginners"
    ]

    def __init__(self, **kwargs):
        super().__init__("money", **kwargs)
        if not self.instructions.get("strategy_override"):
            self.strategy.update({"objective": "Wealth hacking, 20-40s PAYOFF", "pacing": {"pause": 0.3, "v_freq": 3.5, "line_dur": (1.5, 2.2)}})
        
    def get_hook_query(self): 
        queries = self.instructions.get("hook_visual_queries")
        if queries:
            return random.choice(queries)
        return random.choice(["counting cash closeup", "stock market chart screen", "business success office"])
        
    DEFAULT_SCRIPT_PROMPT = (
        "Write the ENTIRE script in {language}. Create a crisp, punchy 20-40 second MONEY/WEALTH video script for: {topics}. "
        "Strictly follow this 3-part structure exactly, outputting exactly 6 or 7 segments in the JSON: "
        "1) Hook (segments 1-2): high-stakes question, controversial statement, or bold promise. "
        "2) Content (middle segments): the core value, trick, or rule, expanded with enough detail to feel complete and satisfying. "
        "3) Ending (final segment): a short call to action or punchline that fully closes the idea. "
        "CRITICAL: Keep every segment punchy, but do NOT rush. No fluff, no repeated openings, no incomplete thought. "
        "Each segment must include at least one concrete visual noun (person, object, place) tied to the line. "
        "Do NOT use the title or topic as a standalone segment. "
        "Each segment must include a 'keyword' that is a 2-4 word visual search query tied to the segment text and MONEY niche. "
        "Avoid generic words and keep keywords specific to finance, investing, cash, or business. "
        "Here are examples of the EXACT tone and structure to emulate:\n"
        "Sample 1:\nHook: 'Want to know if you'll stay poor or get rich?'\nContent: 'Here's the rule: If you can't explain how you'll make money in 5 seconds or less, you're not making it. Example: I sell digital planners on Etsy -> Good. I do business -> You're broke next year.'\nEnding: 'Drop your 5-second money plan below 👇'\n"
        "Sample 2:\nHook: 'The one thing you should NEVER tell anyone if you want to stay rich...'\nContent: 'Never tell people when you're doing well financially. 90% will either get jealous and sabotage you or start asking for money. Stay quiet. Stay winning.'\nEnding: 'Save this if you agree 🔥'\n"
        "Sample 3:\nHook: 'I turned ₹5000 into ₹5 Lakh in 11 months doing this...'\nContent: 'Instead of spending on clothes and parties, I put it into a skill. Learned high-demand skill -> Started charging -> Scaled to 5 Lakh. Stop buying things. Invest in yourself.'\nEnding: 'Comment SKILL if you want the list'\n"
        "Here are examples of highly clickable titles and descriptions in this niche to emulate (start title with emoji):\n"
        "Title: 💰 I Turned ₹500 into ₹2 Lakh in 30 Days 🔥 (Proof)\n"
        "Description: Step-by-step proof. #Money #SideHustle #MakeMoney"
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
        print(f"🔤 [MoneyEngine] Generating script | language={self.language} | script_language={self.script_language}")
        return self.generate_validated_packages(prompt, "MoneyEngine", system_message=sys_msg)
