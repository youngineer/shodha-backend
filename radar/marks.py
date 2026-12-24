"""Reads which jobs are saved, applied or hidden. The page keeps them behind its sign-in, so this signs in the way a browser does."""
import os
from urllib.parse import urlsplit

import requests

from .util import secret

COOKIE = "__Host-session"
TIMEOUT = (5, 15)
REFUSED = {"wrong": "the page says LOGIN_PASSWORD is wrong", "wait": "the page wants 15 minutes without sign-ins after too many wrong passwords"}


class MarksError(Exception):
    """The marks cannot be read. The message never includes the password or the session."""


def site_url(settings):
    return ((os.environ.get("SITE_URL") or "").strip() or settings.get("site_url") or "").rstrip("/")


def read(settings, post=requests.post, get=requests.get):
    """{job id: "saved" | "applied" | "hidden"}. One attempt only: the page locks an address out after a few wrong passwords."""
    password, site = secret("LOGIN_PASSWORD"), urlsplit(site_url(settings))
    if not password:
        raise MarksError("LOGIN_PASSWORD is not set")
    if site.scheme != "https" or not site.netloc:
        raise MarksError("site_url is not an https address")
    origin = f"https://{site.netloc}"
    try:
        # Redirects stay off, because the answer to the sign-in is the redirect itself.
        answer = post(f"{origin}/login", data={"password": password}, headers={"Origin": origin}, allow_redirects=False, timeout=TIMEOUT)
        refused = next((why for sign, why in REFUSED.items() if f"error={sign}" in (answer.headers.get("location") or "")), None)
        session = answer.cookies.get(COOKIE)
        if refused or not session:
            raise MarksError(refused or f"the page did not sign in, HTTP {answer.status_code}")
        reply = get(f"{origin}/api/marks", cookies={COOKIE: session}, allow_redirects=False, timeout=TIMEOUT)
        if reply.status_code != 200:
            raise MarksError(f"the page did not hand over the marks, HTTP {reply.status_code}")
        found = reply.json()["marks"]
        if not isinstance(found, dict):
            raise ValueError
        return found
    except requests.RequestException as exc:
        raise MarksError(f"the page did not answer, {type(exc).__name__}") from None
    except (ValueError, KeyError, TypeError):
        raise MarksError("the page answered with something other than marks") from None
