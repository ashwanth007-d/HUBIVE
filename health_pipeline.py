import os
import sys
import random

# Ensure current directory is in sys.path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from engines.health import HealthEngine

# =====================================================================
# 🥗 HEALTH VIDEO GENERATION INSTRUCTIONS & STRATEGY
# =====================================================================
# Exposing script instructions, pacing, and visual keywords here for easy tuning.
# =====================================================================
VIDEO_INSTRUCTIONS = {
    # The main LLM instruction prompt for scripting:
    "script_prompt": (
        "Write the ENTIRE script in {language} language. Create a 20-40s HEALTH video script for: {topics}. COMPLETE THE VALUE 100%. "
        "THE FINAL SEGMENT MUST BRING A POWERFUL AND FULLY COMPLETED VALUE CONCLUSION—DO NOT LEAVE IT UNFINISHED OR CUT OFF MID-SENTENCE. "
        "Duration MUST be strictly between 20-40s. Exactly 6 segments. MANDATORY: Each segment's text MUST be a complete, well-formed sentence of 10 to 14 words. The total script must be between 60 and 85 words. This is required to ensure the spoken duration is between 20 and 40 seconds. CRITICAL: Every single segment's text MUST be a full, meaningful sentence. Do NOT write short or incomplete sentences. Do NOT use the title or topic as a standalone segment. Each segment must include at least one concrete visual noun (person, object, place) tied to the line. Use visuals aligned with health: nutrition, healthy meals, fitness, or wellness. MANDATORY: Each segment MUST include a 'keyword' field that is a 2-4 word visual search query tied to the segment text and HEALTH niche. "
        "MANDATORY: The story MUST START with a scary negative health hook "
        "(e.g., 'You'll become fat if you don't listen to this' or 'You'll die if you don't do this'). "
        "Write ALL segment text in {language}. Mix up the words according to the specific topic. Don't use the same starting words. Be unique. "
        "Here are examples of highly clickable titles and descriptions in this niche to emulate (always start the title with an appropriate emoji, and add emojis inside the description too):\n"
        "Example 1:\nTitle: 🔥 I Lost 15 kg in 90 Days Without Gym 🏠\n"
        "Description: South Indian diet plan + full results. Easy & practical. #WeightLoss #FatLoss\n"
        "Example 2:\nTitle: 🌙 Drink This Before Bed to Burn Belly Fat Overnight 🔥\n"
        "Description: Tasty night drink that actually works while you sleep. #BellyFat #WeightLossDrink\n"
        "Example 3:\nTitle: ❌ Stop Eating These 7 Tamil Foods for Flat Stomach\n"
        "Description: Common foods secretly making you gain weight. #FlatStomach #HealthyEating\n"
        "Example 4:\nTitle: 💇 How I Cured My Hair Fall in 45 Days Naturally\n"
        "Description: Before & after results + complete routine. #HairGrowth #HairCare\n"
        "Example 5:\nTitle: ☀️ 10 Minute Morning Routine for All Day Energy ⚡\n"
        "Description: Simple routine that changed my energy levels completely. #MorningRoutine #HealthTips"
    ),
    # Niche search queries for visual hook rotation:
    "hook_visual_queries": [
        "delicious healthy food juicy",
        "gym girl working out fitness",
        "gym boy training hard"
    ],
    # Custom strategy overrides (pacing, objectives, tone):
    "strategy_override": {
        "objective": "Nutrition, 20-40s COMPLETE VALUE",
        "pacing": {
            "pause": 0.3, 
            "v_freq": 3.5, 
            "line_dur": (1.8, 2.5)
        }
    }
}

HOT_IDEAS = HealthEngine.HOT_IDEAS

LANGUAGE_MAP = {
    "1": ("en", "English"),
    "2": ("ta", "Tamil"),
    "3": ("hi", "Hindi"),
    "en": ("en", "English"),
    "english": ("en", "English"),
    "ta": ("ta", "Tamil"),
    "tamil": ("ta", "Tamil"),
    "hi": ("hi", "Hindi"),
    "hindi": ("hi", "Hindi"),
}

LANGUAGE_FULL_NAMES = {"en": "English", "ta": "Tamil", "hi": "Hindi"}


def main():
    print("="*50)
    print(" 🥗 HEALTH SHORTS GENERATION PIPELINE")
    print("="*50)

    topic = ""
    language = "en"
    extra_languages = []
    watermark = False
    lang_from_flag = False

    # Strip --watermark flag from argv before positional arg parsing
    if "--watermark" in sys.argv:
        watermark = True
        sys.argv.remove("--watermark")

    # Strip --lang XX flag from argv before positional arg parsing
    if "--lang" in sys.argv:
        idx = sys.argv.index("--lang")
        if idx + 1 < len(sys.argv):
            language = sys.argv[idx + 1].lower()
            lang_from_flag = True
            sys.argv.pop(idx + 1)
            sys.argv.pop(idx)

    if len(sys.argv) > 1:
        topic = sys.argv[1]

    if len(sys.argv) > 2 and not lang_from_flag:
        language = sys.argv[2].lower()
        lang_from_flag = True
        if len(sys.argv) > 3:
            extra_languages = [l.strip().lower() for l in sys.argv[3].split(",") if l.strip()]
    elif len(sys.argv) > 2 and lang_from_flag:
        extra_languages = [l.strip().lower() for l in sys.argv[2].split(",") if l.strip()]

    if not topic:
        print("\n💡 TOPIC TEMPLATE / VIRAL IDEAS:")
        for idx, idea in enumerate(HOT_IDEAS, 1):
            print(f"   [{idx:02d}] {idea}")
        print("   [Enter] Random Viral Hot Idea")
        try:
            user_input = input("\nEnter video topic or number (leave blank for random): ").strip().strip('\r')
        except KeyboardInterrupt:
            print("\nCancelled.")
            return
        
        if not user_input:
            chosen = random.choice(HOT_IDEAS)
            print(f"🪄 Selected random hot idea: '{chosen}'")
            topic = chosen
        elif user_input.isdigit() and 1 <= int(user_input) <= len(HOT_IDEAS):
            chosen = HOT_IDEAS[int(user_input) - 1]
            print(f"🪄 Selected idea: '{chosen}'")
            topic = chosen
        else:
            topic = user_input
    
    # Interactive language selection (only if not passed via CLI)
    if not lang_from_flag:
        print("\n🌐 SELECT LANGUAGE:")
        print("   [1] English (default)")
        print("   [2] Tamil")
        print("   [3] Hindi")
        try:
            lang_input = input("\nEnter language number or name (leave blank for English): ").strip().strip('\r').lower()
        except KeyboardInterrupt:
            print("\nCancelled.")
            return
        
        if lang_input:
            matched = LANGUAGE_MAP.get(lang_input)
            if matched:
                language = matched[0]
                print(f"🗣️  Language set to: {matched[1]}")
            else:
                print(f"⚠️  Unknown language '{lang_input}', defaulting to English.")
                language = "en"
        else:
            language = "en"
            print("🗣️  Language set to: English (default)")

    lang_full = LANGUAGE_FULL_NAMES.get(language, "English")
    engine = HealthEngine(language=language, extra_languages=extra_languages, instructions=VIDEO_INSTRUCTIONS,
                          script_language=lang_full, watermark=watermark)
        
    print(f"\n🎬 Initializing Healthy Foods / Nutrition Pipeline...")
    print(f"   ➤ Topic:         {topic}")
    print(f"   ➤ Main Language: {lang_full} ({language.upper()})")
    if watermark:
        print("   ➤ Mode:          🔖 FREE TRIAL Watermark")
    if extra_languages:
        print(f"   ➤ Extra Tracks:  {', '.join(extra_languages).upper()}")
    print("-"*50)
    
    url = engine.run_single_video(topic)
    
    print("\n" + "="*50)
    if url:
        print(" 🎉 PIPELINE RUN COMPLETE SUCCESSFUL!")
        print(f" 🔗 Local Output Folder / Zip URL: {url}")
    else:
        print(" ❌ PIPELINE FAILED. Check logs above for details.")
    print("="*50)

if __name__ == "__main__":
    main()
