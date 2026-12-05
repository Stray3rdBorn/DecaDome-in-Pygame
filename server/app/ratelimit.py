# Redis errors are caught so a Redis outage never blocks a score
import redis
# sends the 429 answer
from fastapi import HTTPException

# the shared Redis connection module
from . import cache

# scores allowed per account in one window
SCORE_LIMIT = 10
# window in seconds, 1 minute
SCORE_WINDOW = 60


# called at the start of the score endpoint with the account id from the token
def check_score_rate(user_id):
    # one counter per account
    key = f"score_user:{user_id}"
    try:
        # creates the counter with an expiry only when it does not exist yet
        cache.redis_client.set(key, 0, ex=SCORE_WINDOW, nx=True)
        # adds one and returns the new total
        total = cache.redis_client.incr(key)
    except redis.RedisError:
        # Redis is down, so the limit is skipped
        return
    # every post counts, and the 11th in a minute is refused
    if total > SCORE_LIMIT:
        # same message and wait header as the other limits
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in a few minutes.",
                            headers={"Retry-After": str(SCORE_WINDOW)})
