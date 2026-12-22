import os
import time
from datetime import datetime, timedelta
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE")
BUCKET_NAME = "video_bucket"

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

def cleanup_old_files(max_age_minutes=60):
    print(f"[{datetime.now()}] Starting cleanup of files older than {max_age_minutes} minutes...")
    
    # 1. List files in temp/
    try:
        # Note: This lists files iteratively. 
        # For simplicity, we are looking at the 'temp/' folder structure
        res = supabase.storage.from_(BUCKET_NAME).list("temp")
        
        if not res:
            print("No temporary files found.")
            return

        now = datetime.now()
        
        for item in res:
            # item['created_at'] is usually available in Supabase object metadata
            # Format: '2024-04-22T08:00:00.000Z'
            created_at_str = item.get('created_at')
            if not created_at_str:
                continue
                
            created_at = datetime.fromisoformat(created_at_str.replace('Z', '+00:00'))
            age = now.timestamp() - created_at.timestamp()
            
            if age > (max_age_minutes * 60):
                print(f"Deleting expired folder/file: temp/{item['name']}")
                # We need to delete the folder or individual files
                # Supabase storage.remove works on files. 
                # If it's a folder, we need to list its contents and delete them.
                delete_folder(f"temp/{item['name']}")
                
    except Exception as e:
        print(f"Cleanup error: {e}")

def delete_folder(path):
    """Recursively list and delete all files in a storage folder."""
    try:
        files = supabase.storage.from_(BUCKET_NAME).list(path)
        if not files:
            return
            
        file_paths = []
        for f in files:
            full_path = f"{path}/{f['name']}"
            # Check if it's a file or subfolder (Supabase simplified list doesn't always show dir vs file clearly)
            # but usually we can try to delete it
            file_paths.append(full_path)
            
        if file_paths:
            supabase.storage.from_(BUCKET_NAME).remove(file_paths)
            print(f"Removed {len(file_paths)} files from {path}")
    except Exception as e:
        print(f"Error deleting folder {path}: {e}")

if __name__ == "__main__":
    cleanup_old_files()
