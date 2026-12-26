import importlib.util
import os
import sys
from dotenv import load_dotenv

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(ROOT_DIR, ".env"))

# Load media_providers directly so this script does not require Supabase credentials.
_MP_PATH = os.path.join(ROOT_DIR, "engines", "media_providers.py")
_spec = importlib.util.spec_from_file_location("media_providers", _MP_PATH)
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)

NICHES = {
    "money": ["luxury car", "mansion", "counting money", "trading chart", "business meeting", "gold coins", "wall street", "success"],
    "creepy": ["abandoned house", "dark forest", "creepy shadow", "foggy road", "spooky cemetery", "scary hallway", "old hospital", "glitch"],
    "health": ["fresh salad", "gym workout", "running", "drinking water", "meditation", "healthy food", "yoga", "smoothie"],
}

ASSETS_DIR = os.path.join(ROOT_DIR, "assets")


def main():
    has_coverr = bool(mp.get_coverr_keys())
    has_pixabay = bool(mp.get_pixabay_keys())
    has_pexels = bool(mp.get_pexels_keys())

    if not (has_coverr or has_pixabay or has_pexels):
        print("❌ No stock video API keys found in .env (set COVERR_API_KEY, PIXABAY_API_KEY, or legacy PEXELS).")
        sys.exit(1)

    print("📥 Starting Local Asset Pool Generation...")
    print(
        f"   Enabled providers — Coverr: {has_coverr}, Pixabay: {has_pixabay}, Pexels (legacy fallback): {has_pexels}"
    )

    for niche, queries in NICHES.items():
        niche_dir = os.path.join(ASSETS_DIR, niche)
        os.makedirs(niche_dir, exist_ok=True)

        print(f"\n🎥 Fetching for niche: {niche.upper()}")
        count = 0
        target = 25

        for query in queries:
            if count >= target:
                break
            print(f"  🔍 Querying: '{query}'")

            candidates = mp.fetch_stock_video_candidates(
                query=query,
                redis_client=None,
                per_page=15,
                providers=mp.DEFAULT_PROVIDER_ORDER,
                allow_query_fallback=False,
                use_cache=False,
            )

            if not candidates:
                print("    ⚠️ No clips returned across configured providers.")
                continue

            for cand in candidates:
                if count >= target:
                    break

                safe_name = cand["id"].replace(":", "_")
                filename = f"{safe_name}.mp4"
                filepath = os.path.join(niche_dir, filename)

                if os.path.exists(filepath):
                    print(f"    ⏩ Skipping {filename} (already exists)")
                    count += 1
                    continue

                print(f"    ⬇️ Downloading {filename} ({cand['provider']})...")
                try:
                    ok, reason = mp.download_video_file(cand["url"], filepath, timeout=30)
                    if ok:
                        count += 1
                    else:
                        print(f"    ⚠️ Rejected {filename}: {reason}")
                except Exception as err:
                    print(f"    ❌ Download failed for {filename}: {err}")

        print(f"✅ Downloaded {count} assets for {niche}.")


if __name__ == "__main__":
    main()
