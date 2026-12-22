import os
import json
import boto3

if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
    try:
        import imageio_ffmpeg
        imageio_ffmpeg.get_ffmpeg_exe = lambda: "/usr/bin/ffmpeg"
        print("✅ Monkeypatched imageio_ffmpeg in worker to use /usr/bin/ffmpeg")
    except Exception as _me:
        print(f"⚠️ Failed to monkeypatch imageio_ffmpeg: {_me}")

    _secret_name = os.getenv("SETTINGS_SECRET_NAME", "vid-gen-backend-secret")
    _region_name = os.getenv("AWS_REGION", "ap-south-1")
    print(f"🕵️ Worker Lambda environment detected. Loading config from Secrets Manager...")
    try:
        _session = boto3.session.Session()
        _client = _session.client(service_name='secretsmanager', region_name=_region_name)
        _response = _client.get_secret_value(SecretId=_secret_name)
        if 'SecretString' in _response:
            _secrets = json.loads(_response['SecretString'])
            for _key, _value in _secrets.items():
                os.environ[_key] = str(_value)
            print(f"✅ Worker loaded settings from Secrets Manager.")
    except Exception as _e:
        print(f"❌ Failed to load settings from Secrets Manager: {_e}")

import worker

def handler(event, context):
    print("λ AWS Lambda Worker Handler Invoked")
    
    # We will wrap the worker's main loop and forcibly exit it when Lambda timeout nears.
    # To do this cleanly without modifying the user's worker.py (since it's a tight loop), 
    # we can just run it in a thread and kill it, or since python threads can't be easily killed,
    # we use a daemon thread and wait with a timeout.
    
    import threading
    worker_thread = threading.Thread(target=worker.main, daemon=True)
    worker_thread.start()
    
    # Calculate how long we have until lambda timeout (leave 5 seconds buffer)
    rem_ms = context.get_remaining_time_in_millis()
    wait_time_sec = (rem_ms / 1000.0) - 10.0
    
    if wait_time_sec > 0:
        worker_thread.join(timeout=wait_time_sec)
        
    print("⏳ Lambda environment is timing out. Stopping worker gracefully.")
    return {"statusCode": 200, "body": "Worker finished execution window."}
