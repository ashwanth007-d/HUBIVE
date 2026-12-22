#!/usr/bin/env python3
import sys
import os
import subprocess

def main():
    args = sys.argv[1:]
    if not args:
        print("Usage: ./run script [new] [money|creepy|health] [args...]")
        print("       ./run script new money   → generate with FREE TRIAL watermark")
        return

    # Handle optional "script" prefix if present
    if args[0].lower() == "script":
        args = args[1:]
    
    if not args:
        print("Please specify a niche: money, creepy, or health.")
        print("Example: ./run script money")
        return

    # Handle watermark mode: ./run script new <niche>
    watermark = False
    if args[0].lower() == "new":
        watermark = True
        args = args[1:]
        if not args:
            print("Please specify a niche after 'new': money, creepy, or health.")
            print("Example: ./run script new money")
            return
        print("🔖 WATERMARK MODE: Video will be generated with FREE TRIAL overlay.")

    niche = args[0].lower()
    additional_args = args[1:]

    mapping = {
        "money": "money_pipeline.py",
        "creepy": "creepy_pipeline.py",
        "health": "health_pipeline.py"
    }

    target_script = mapping.get(niche)
    if not target_script:
        print(f"Unknown niche: {niche}. Available: money, creepy, health.")
        return

    script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), target_script)
    if not os.path.exists(script_path):
        print(f"❌ Target runner script '{target_script}' not found at {script_path}!")
        return

    # Inject --watermark flag when running in trial/preview mode
    if watermark:
        additional_args = additional_args + ["--watermark"]

    # Invoke the standalone runner script, forwarding all additional CLI arguments
    cmd = [sys.executable, script_path] + additional_args
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as e:
        print(f"\n❌ Pipeline execution finished with error: {e}")
    except KeyboardInterrupt:
        print("\n👋 Cancelled by user.")

if __name__ == "__main__":
    main()
