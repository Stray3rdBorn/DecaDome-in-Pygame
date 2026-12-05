# a connection that is refused at once, used to simulate Redis being down
import redis
# builds requests without a running server
from django.test import RequestFactory
# the helper that picks the visitor's address
from accounts.limits import client_ip
# the Redis module whose connection the tests replace
from app import cache
# the django user model, needed for a real account
from django.contrib.auth.models import User


# sends one login from a chosen username and address
def login(client, username, ip, password="wrong-password"):
    # the first address in the header is the visitor, the second is Render's proxy
    return client.post("/api/login", {"username": username, "password": password},
                       content_type="application/json", HTTP_X_FORWARDED_FOR=f"{ip}, 10.0.0.1")


# five wrong tries on one username block the sixth, even from a new address
def test_username_is_blocked_after_five_wrong_tries(django_client):
    # five wrong tries from five different addresses
    for n in range(5):
        # each one is refused as wrong, not blocked
        assert login(django_client, "stray", f"1.1.1.{n}").status_code == 401
    # the sixth is blocked even from a fresh address
    assert login(django_client, "stray", "9.9.9.9").status_code == 429


# upper and lower case spellings of a username share one counter
def test_username_counter_ignores_case(django_client):
    # five wrong tries spelled with capitals
    for n in range(5):
        # each one is refused as wrong
        assert login(django_client, "STRAY", f"2.2.2.{n}").status_code == 401
    # the lower case spelling is blocked too
    assert login(django_client, "stray", "9.9.9.9").status_code == 429


# ten wrong tries from one address block the eleventh, but another address is fine
def test_address_is_blocked_after_ten_wrong_tries(django_client):
    # ten wrong tries on ten different usernames
    for n in range(10):
        # each one is refused as wrong, not blocked
        assert login(django_client, f"user{n}", "3.3.3.3").status_code == 401
    # the eleventh from the same address is blocked
    assert login(django_client, "another", "3.3.3.3").status_code == 429
    # a different address is not affected
    assert login(django_client, "another", "4.4.4.4").status_code == 401


# the blocked answer is generic and carries a wait time
def test_blocked_answer_is_generic_with_wait_time(django_client):
    # five wrong tries use up the username limit
    for n in range(5):
        login(django_client, "stray", f"5.5.5.{n}")
    # the sixth is blocked
    response = login(django_client, "stray", "9.9.9.9")
    # the status is 429
    assert response.status_code == 429
    # the message does not say which account or limit was hit
    assert response.json() == {"detail": "Too many attempts. Try again in a few minutes."}
    # the wait time is the login window in seconds
    assert response["Retry-After"] == "600"


# a right password resets the username counter
def test_right_password_resets_the_username_counter(django_client):
    # a real account
    User.objects.create_user("stray", password="a-long-password-123")
    # four wrong tries, one below the limit
    for n in range(4):
        # each one is refused as wrong
        assert login(django_client, "stray", f"6.6.6.{n}").status_code == 401
    # the right password still works and clears the counter
    assert login(django_client, "stray", "6.6.6.9", "a-long-password-123").status_code == 200
    # four more wrong tries are allowed again, which proves the reset
    for n in range(4):
        # each one is refused as wrong, not blocked
        assert login(django_client, "stray", f"7.7.7.{n}").status_code == 401


# ten register tries per hour are allowed per address
def test_register_is_limited_per_address(django_client):
    # sends one register try with a password too weak to pass
    def register(ip):
        return django_client.post("/api/register", {"username": "x", "password": "1"},
                                  content_type="application/json", HTTP_X_FORWARDED_FOR=f"{ip}, 10.0.0.1")
    # ten failed tries are answered normally
    for _ in range(10):
        # a weak password gives 400
        assert register("8.8.8.8").status_code == 400
    # the eleventh is blocked
    assert register("8.8.8.8").status_code == 429
    # another address is not affected
    assert register("8.8.4.4").status_code == 400


# ten admin login posts per address are allowed, the eleventh is blocked
def test_admin_login_is_limited_per_address(django_client):
    # ten posts are answered by the admin page itself
    for _ in range(10):
        # the posts are not blocked
        assert django_client.post("/admin/login/", {"username": "a", "password": "b"},
                                  HTTP_X_FORWARDED_FOR="9.9.1.1, 10.0.0.1").status_code != 429
    # the eleventh is blocked
    assert django_client.post("/admin/login/", {"username": "a", "password": "b"},
                              HTTP_X_FORWARDED_FOR="9.9.1.1, 10.0.0.1").status_code == 429


# the eleventh score in a minute is refused, and another account is not affected
def test_score_limit_per_account(client, make_user):
    # a valid score body
    body = {"score": 100, "wave_reached": 1, "won": False}
    # ten scores pass
    for _ in range(10):
        # each one is saved
        assert client.post("/scores", json=body, headers=make_user(7, "stray")).status_code == 201
    # the eleventh is refused with the wait time
    blocked = client.post("/scores", json=body, headers=make_user(7, "stray"))
    # the status is 429
    assert blocked.status_code == 429
    # the wait time is the score window in seconds
    assert blocked.headers["retry-after"] == "60"
    # another account has its own counter
    assert client.post("/scores", json=body, headers=make_user(8, "other")).status_code == 201


# a request without a token is refused before it counts
def test_unauthorised_scores_do_not_use_the_limit(client, make_user):
    # a valid score body
    body = {"score": 100, "wave_reached": 1, "won": False}
    # twenty requests with no token are all 401
    for _ in range(20):
        # none of them is a 429
        assert client.post("/scores", json=body).status_code == 401
    # the real account still has its full allowance
    assert client.post("/scores", json=body, headers=make_user(7, "stray")).status_code == 201


# logins and scores keep working when Redis is down
def test_everything_still_works_when_redis_is_down(client, django_client, make_user, monkeypatch):
    # built like the real connection in cache.py, pointing at a port where nothing listens, so every call fails at once
    dead = redis.Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    # replaces the fake Redis with the dead one
    monkeypatch.setattr(cache, "redis_client", dead)
    # a wrong login is answered normally and does not crash
    assert login(django_client, "stray", "1.2.3.4").status_code == 401
    # a score is saved normally
    body = {"score": 100, "wave_reached": 1, "won": False}
    # the limit is skipped
    assert client.post("/scores", json=body, headers=make_user(7, "stray")).status_code == 201


# the visitor's address is read from the right place
def test_client_ip_reads_the_entry_before_the_proxy():
    # a factory that builds requests
    factory = RequestFactory()
    # two entries, the visitor first and the proxy last
    assert client_ip(factory.get("/", HTTP_X_FORWARDED_FOR="1.2.3.4, 10.0.0.1")) == "1.2.3.4"
    # a visitor who adds a fake first entry cannot change which entry is used
    assert client_ip(factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 1.2.3.4, 10.0.0.1")) == "1.2.3.4"
    # one entry is used as it is
    assert client_ip(factory.get("/", HTTP_X_FORWARDED_FOR="5.6.7.8")) == "5.6.7.8"
    # no header falls back to the direct connection
    assert client_ip(factory.get("/")) == "127.0.0.1"
