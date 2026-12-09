"""One browser identity for every per-user record.

Users have no accounts. The page's first call, GET /me with the header X-GRC-Page: 1, gets a random
identity when it has none: an HttpOnly cookie that the page's JavaScript can't read or lose separately
(so no localStorage id and no X-Client-ID header: everything one browser saves is found again with the
same cookie).
Everything per user is keyed off that one token:
  learner memory, practice rounds   learners/<sha256(token)>/memory.json   (learner_store.py)
  saved answers and progress        user_hash = HMAC(salt, token)          (sessions_db.py)
  consent records, withdraw code    the same user_hash                     (main.py)
  session folder ownership          owner.json holds the same user_hash    (main.py)
The token itself is never stored.
"""
from __future__ import annotations

import re
import secrets

from fastapi import HTTPException, Request

COOKIE = "grc_learner"           # the name practice rounds already used, so existing memory is kept
MAX_AGE = 365 * 86400
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def valid(token) -> bool:
    return isinstance(token, str) and TOKEN.fullmatch(token) is not None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token(request: Request) -> str:
    """This request's browser token (set by the middleware below; a fresh one if it's missing)."""
    t = getattr(request.state, "browser_token", None)
    if not valid(t):
        t = request.cookies.get(COOKIE)
        if not valid(t):
            t = new_token()
        request.state.browser_token = t
    return t


def require(request: Request, what: str):
    """403 when the request sent no identity cookie. With cookies off every request is a new browser,
    so whatever it saved would belong to an identity nobody holds: nobody could find or delete it."""
    if getattr(request.state, "browser_fresh", False):
        raise HTTPException(403, f"Cookies are off in this browser, so {what} can't be kept. "
                                 "Turn cookies on for this site and try again.")


PAGE_HEADER = "x-grc-page"               # the page sends "X-GRC-Page: 1" (src/frontend/app.js)


def asks_for_identity(request: Request) -> bool:
    return request.method == "GET" and request.url.path.rstrip("/").endswith("/me") \
        and request.headers.get(PAGE_HEADER) == "1"


def install(app):
    """Read the cookie on every request; set it on every response: a new browser gets a new token,
    a known one its own token again with a fresh MAX_AGE, so a browser in use never loses its history."""
    @app.middleware("http")
    async def browser_identity(request: Request, call_next):
        sent = request.cookies.get(COOKIE)
        fresh = not valid(sent)
        request.state.browser_token = new_token() if fresh else sent
        request.state.browser_fresh = fresh          # no cookie sent: main.rate_limit pools these
        response = await call_next(request)
        if fresh and not asks_for_identity(request):
            # A link, form or redirect from another site never carries a SameSite=Strict cookie, even when
            # this browser has one: a new cookie on such a request would replace it and cut the browser off
            # from its history. So only the page's own GET /me (a custom header, which another site can't
            # send without a CORS preflight that is never granted) gets one. Others keep nothing.
            return response
        # Secure on https (Cloud Run; uvicorn trusts X-Forwarded-Proto, see the Dockerfile);
        # plain http for docker compose on localhost, where a Secure cookie would be dropped.
        response.set_cookie(COOKIE, request.state.browser_token, max_age=MAX_AGE, httponly=True,
                            secure=request.url.scheme == "https", samesite="strict", path="/")
        return response
