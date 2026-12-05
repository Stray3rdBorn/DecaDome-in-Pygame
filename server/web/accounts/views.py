import json

from django.contrib.auth import authenticate
from django.contrib.auth.forms import UserCreationForm
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .limits import (LOGIN_IP_LIMIT, LOGIN_NAME_LIMIT, LOGIN_WINDOW, REGISTER_LIMIT, REGISTER_WINDOW,
                     add, blocked_response, clear, client_ip, count)
from .tokens import make_token


def read_json(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def token_response(user, status):
    return JsonResponse({"token": make_token(user), "username": user.username}, status=status)


# register skips the CSRF check because the game sends no cookies
@csrf_exempt
# only POST is accepted
@require_POST
def register(request):
    # one counter per address
    key = f"register_ip:{client_ip(request)}"
    # refuses when the address used up its tries
    if count(key) >= REGISTER_LIMIT:
        # sends the 429 answer
        return blocked_response(REGISTER_WINDOW)
    # every try counts, so spam is limited even when it fails
    add(key, REGISTER_WINDOW)
    # reads the JSON body
    data = read_json(request)
    # the chosen password
    password = data.get("password", "")
    # Django's form runs the username and password rules
    form = UserCreationForm({"username": data.get("username", ""), "password1": password, "password2": password})
    # a rule failed
    if not form.is_valid():
        # the first message is sent back
        first_error = next(iter(form.errors.values()))[0]
        # 400 with the reason
        return JsonResponse({"detail": first_error}, status=400)
    # creates the account and returns a token
    return token_response(form.save(), 201)


# login skips the CSRF check because the game sends no cookies
@csrf_exempt
# only POST is accepted
@require_POST
def login(request):
    # reads the JSON body
    data = read_json(request)
    # str turns a non text value into text so the key never breaks
    username = str(data.get("username", ""))
    # counter for failures from this address
    ip_key = f"login_ip:{client_ip(request)}"
    # counter for failures on this username, lower case and capped in length
    name_key = f"login_name:{username.lower()[:150]}"
    # refuses before checking the password, so a blocked guesser learns nothing
    if count(ip_key) >= LOGIN_IP_LIMIT or count(name_key) >= LOGIN_NAME_LIMIT:
        # sends the 429 answer
        return blocked_response(LOGIN_WINDOW)
    # checks the password against the stored hash
    user = authenticate(username=username, password=data.get("password", ""))
    # wrong name or wrong password
    if user is None:
        # counts the failure against the address
        add(ip_key, LOGIN_WINDOW)
        # counts the failure against the username
        add(name_key, LOGIN_WINDOW)
        # one message for both cases
        return JsonResponse({"detail": "Wrong username or password"}, status=401)
    # a right password resets the username counter
    clear(name_key)
    # returns a token
    return token_response(user, 200)
