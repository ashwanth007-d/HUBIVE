import os
import requests
import json
import random
from dotenv import load_dotenv

load_dotenv()

PEXELS_KEYS = [k.strip() for k in os.getenv("PEXELS", "").split(",") if k.strip()]
if not PEXELS_KEYS:
    print("❌ No PEXELS API keys found in .env")
    exit(1)

NICHES = {
    "money": ["luxury car", "mansion", "counting money", "trading chart", "business meeting", "gold coins", "wall street", "success"],
    "creepy": ["abandoned house", "dark forest", "creepy shadow", "foggy road", "spooky cemetery", "scary hallway", "old hospital", "glitch"],
    "health": ["fresh salad", "gym workout", "running", "drinking water", "meditation", "healthy food", "yoga", "smoothie"]
}

ASSETS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "assets"))

def download_video(url, path):
    try:
        r = requests.get(url, stream=True, timeout=20)
        r.raise_for_status()
        with open(path, 'wb') as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
        return True
    except Exception as e:
        print(f"Error downloading {url}: {e}")
        return False

def main():
    print(f"📥 Starting Local Asset Pool Generation...")
    
    for niche, queries in NICHES.items():
        niche_dir = os.path.join(ASSETS_DIR, niche)
        os.makedirs(niche_dir, exist_ok=True)
        
        print(f"\n🎥 Fetching for niche: {niche.upper()}")
        count = 0
        target = 25 # Let's aim for 25 clips per niche
        
        for query in queries:
            if count >= target: break
            print(f"  🔍 Querying: '{query}'")
            
            api_key = random.choice(PEXELS_KEYS)
            headers = {"Authorization": api_key}
            url = f"https://api.pexels.com/videos/search?query={query}&per_page=15&orientation=portrait"
            
            try:
                res = requests.get(url, headers=headers, timeout=10)
                if res.status_code == 200:
                    data = res.json()
                    videos = data.get("videos", [])
                    
                    for v in videos:
                        if count >= target: break
                        
                        # Find HD file
                        video_files = v.get("video_files", [])
                        best_file = None
                        for vf in video_files:
                            if vf.get("width") == 720 or vf.get("height") == 1280:
                                best_file = vf
                                break
                        if not best_file and video_files:
                            best_file = sorted(video_files, key=lambda x: x.get("width", 0)*x.get("height", 0), reverse=True)[0]
                            
                        if best_file:
                            link = best_file["link"]
                            vid_id = v["id"]
                            filepath = os.path.join(niche_dir, f"{vid_id}.mp4")
                            
                            if os.path.exists(filepath):
                                print(f"    ⏩ Skipping {vid_id}.mp4 (already exists)")
                                count += 1
                                continue
                                
                            print(f"    ⬇️ Downloading {vid_id}.mp4...")
                            if download_video(link, filepath):
                                count += 1
                else:
                    print(f"    ❌ API Error: {res.status_code}")
            except Exception as e:
                print(f"    ❌ Request failed: {e}")
                
        print(f"✅ Downloaded {count} assets for {niche}.")

if __name__ == "__main__":
    main()
