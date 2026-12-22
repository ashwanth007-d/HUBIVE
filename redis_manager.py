import redis
import os

class FallbackRedis:
    def __init__(self, urls):
        self.urls = urls
        self.current_index = 0
        self.client = None
        self._connect()

    def _connect(self):
        if not self.urls:
            return
            
        for i in range(len(self.urls)):
            idx = (self.current_index + i) % len(self.urls)
            url = self.urls[idx]
            try:
                temp_client = redis.Redis.from_url(url, decode_responses=True)
                temp_client.ping()
                self.client = temp_client
                self.current_index = idx
                print(f"✅ Connected to Redis at {url.split('@')[-1] if '@' in url else url}")
                return
            except Exception as e:
                print(f"⚠️ Could not connect to Redis at {url.split('@')[-1] if '@' in url else url}: {e}")
        self.client = None
        print("❌ All Redis URLs failed.")

    def __bool__(self):
        if not self.client:
            self._connect()
        return self.client is not None

    def __getattr__(self, name):
        if not self.client:
            self._connect()
            if not self.client:
                raise redis.RedisError("No active Redis connection")
        
        # Avoid recursion issues with internal attributes if accessed directly
        if name in ['urls', 'current_index', 'client', '_connect']:
            return super().__getattribute__(name)
            
        attr = getattr(self.client, name)
        
        if callable(attr):
            def wrapper(*args, **kwargs):
                retries = len(self.urls)
                for attempt in range(retries):
                    try:
                        return getattr(self.client, name)(*args, **kwargs)
                    except (redis.ConnectionError, redis.TimeoutError, redis.RedisError) as e:
                        print(f"⚠️ Redis error during '{name}': {e}. Trying next URL...")
                        self.current_index = (self.current_index + 1) % len(self.urls)
                        self._connect()
                        if not self.client:
                            raise e
                raise redis.RedisError("All Redis connections failed during retry")
            return wrapper
        return attr

_redis_client_instance = None
_last_redis_urls_raw = None

def get_redis_client():
    global _redis_client_instance
    global _last_redis_urls_raw
    
    redis_url_raw = os.getenv("REDIS_URL") or ""
    
    # If the env var changed or we haven't initialized yet
    if redis_url_raw != _last_redis_urls_raw:
        redis_urls = [url.strip() for url in redis_url_raw.split(",") if url.strip()]
        if not redis_urls:
            _redis_client_instance = None
        else:
            _redis_client_instance = FallbackRedis(redis_urls)
        _last_redis_urls_raw = redis_url_raw
        
    return _redis_client_instance
