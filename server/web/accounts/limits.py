# Redis errors are caught so a Redis outage never blocks a login
import redis
# builds the 429 answer
from django.http import JsonResponse

# wrong passwords allowed per address
LOGIN_IP_LIMIT = 10
# wrong passwords allowed per username, from any address
LOGIN_NAME_LIMIT = 5
# login block length in seconds, 10 minutes
LOGIN_WINDOW = 600
# register tries allowed per address
REGISTER_LIMIT = 10
# register window in seconds, 1 hour
REGISTER_WINDOW = 3600
# admin login posts allowed per address
ADMIN_LIMIT = 10
# admin window in seconds, 10 minutes
ADMIN_WINDOW = 600


# returns the shared Redis connection used by the leaderboard
def get_redis():
    # imported here because manage.py commands run without the app package on the path
    from app import cache
    # read at call time so tests can swap in a fake Redis
    return cache.redis_client


# finds the visitor's address behind Render's proxy
def client_ip(request):
    # the header lists every address the request passed through
    header = request.META.get("HTTP_X_FORWARDED_FOR", "")
    # splits the list and drops blank entries
    parts = [part.strip() for part in header.split(",") if part.strip()]
    # Render adds its own hop last, so the visitor is the entry before it
    if len(parts) >= 2:
        # the visitor's address
        return parts[-2]
    # one entry is used as it is, no header falls back to the direct connection
    return parts[0] if parts else request.META.get("REMOTE_ADDR", "unknown")


# reads how many failures a key has, 0 when the key does not exist
def count(key):
    try:
        # Redis returns text or nothing, so convert and default to 0
        return int(get_redis().get(key) or 0)
    except redis.RedisError:
        # Redis is down, so the limit is skipped and login keeps working
        return 0


# adds one failure to a key
def add(key, window):
    try:
        # the connection used for both steps
        r = get_redis()
        # creates the key with an expiry only when it is missing
        r.set(key, 0, ex=window, nx=True)
        # adds one to the counter
        r.incr(key)
    except redis.RedisError:
        # Redis is down, so nothing is counted
        pass


# deletes a counter
def clear(key):
    try:
        # removes the key at once
        get_redis().delete(key)
    except redis.RedisError:
        # Redis is down, so there is nothing to clear
        pass


# the answer sent when a limit is reached
def blocked_response(window):
    # status 429 means too many requests, and the message is the same for every limit
    response = JsonResponse({"detail": "Too many attempts. Try again in a few minutes."}, status=429)
    # tells the client how many seconds to wait
    response["Retry-After"] = str(window)
    # sends the answer
    return response


# runs on every request before the views
class AdminLimitMiddleware:
    # Django passes the next step in the chain when the class is created
    def __init__(self, get_response):
        # keeps the next step for later
        self.get_response = get_response

    # runs once per request
    def __call__(self, request):
        # only the admin login form post is counted
        if request.method == "POST" and request.path == "/admin/login/":
            # one counter per address
            key = f"admin_ip:{client_ip(request)}"
            # refuses when the address used up its tries
            if count(key) >= ADMIN_LIMIT:
                # sends the 429 answer
                return blocked_response(ADMIN_WINDOW)
            # every post counts, right password or not
            add(key, ADMIN_WINDOW)
        # lets the request continue to the next step
        return self.get_response(request)
