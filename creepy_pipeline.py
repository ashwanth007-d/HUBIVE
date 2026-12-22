import os
import sys
import random

# Ensure current directory is in sys.path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from engines.creepy import CreepyEngine

# =====================================================================
# 👻 CREEPY VIDEO GENERATION INSTRUCTIONS & STRATEGY
# =====================================================================
# Exposing script instructions, pacing, and visual keywords here for easy tuning.
# =====================================================================
VIDEO_INSTRUCTIONS = {
    # The main LLM instruction prompt for scripting:
    "script_prompt": (
        "Write the ENTIRE script in {language} language. Create a 20-40s HORROR video script for: {topics}. STORY MUST BE 100% COMPLETE. NO CLIFFHANGERS. "
        "THE FINAL SEGMENT MUST BRING A TERRIFYING AND FULLY COMPLETED CONCLUSION TO THE STORY—DO NOT LEAVE IT UNFINISHED OR CUT OFF MID-SENTENCE. "
        "Duration MUST be strictly between 20-40s. Exactly 6 segments. MANDATORY: Each segment's text MUST be a complete, well-formed sentence of 10 to 14 words. The total script must be between 60 and 85 words. This is required to ensure the spoken duration is between 20 and 40 seconds. CRITICAL: Every single segment's text MUST be a full, meaningful sentence. Do NOT write short or incomplete sentences. Do NOT use the title or topic as a standalone segment. Each segment must include at least one concrete visual noun (person, object, place) tied to the line. MANDATORY: Each segment MUST include a 'keyword' field that is a 2-4 word visual search query tied to the segment text and HORROR niche. "
        "MANDATORY: The story MUST START with a terrifying negative hook "
        "(e.g., 'You will die if you don't listen to this story fully' or 'You will die if you do this again'). "
        "Write ALL segment text in {language}. Mix up the words according to the specific story. Don't use the same starting words. Be unique. "
        "Here are examples of highly clickable titles and descriptions in this niche to emulate (always start the title with an appropriate emoji, and add emojis inside the description too):\n"
        "Example 1:\nTitle: 😱 The Chennai Girl Who Never Came Back From Night Walk\n"
        "Description: Shocking true story from Chennai. Even police were terrified. #Creepy #TrueCrime #Horror\n"
        "Example 2:\nTitle: 🏖️ 3AM Challenge in Abandoned Mental Hospital 😨\n"
        "Description: We regretted it badly. Real paranormal activity caught. #Haunted #3AMChallenge #Ghost\n"
        "Example 3:\nTitle: 🌙 If You Hear This Sound at Night in Tamil Nadu – RUN!\n"
        "Description: Real scary experiences from Tamil Nadu villages. #TamilHorror #CreepyStories\n"
        "Example 4:\nTitle: 📹 My CCTV Caught My Dead Grandma Walking at 2AM 👻\n"
        "Description: True incident. Full footage + reaction. Very disturbing. #Paranormal #Scary\n"
        "Example 5:\nTitle: 🚗 Never Stop If You See This Number Plate at Night 😱\n"
        "Description: Multiple real horror stories from Indian highways. #HorrorStories #Ghost"
    ),
    # Niche search queries for visual hook rotation:
    "hook_visual_queries": [
        "creepy ghost figure night",
        "scary abandoned well",
        "dark forest shadow entity"
    ],
    # Custom strategy overrides (pacing, objectives, tone):
    "strategy_override": {
        "objective": "Dread, 20-40s COMPLETE STORY",
        "pacing": {
            "pause": 1.0, 
            "v_freq": 3.5, 
            "line_dur": (2.2, 3.0)
        }
    }
}

HOT_IDEAS = CreepyEngine.HOT_IDEAS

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
    print(" 👻 CREEPY SHORTS GENERATION PIPELINE")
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
    engine = CreepyEngine(language=language, extra_languages=extra_languages, instructions=VIDEO_INSTRUCTIONS,
                          script_language=lang_full, watermark=watermark)
        
    print(f"\n🎬 Initializing Creepy Story Telling Pipeline...")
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
