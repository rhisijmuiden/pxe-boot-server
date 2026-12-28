"""Users, password hashing and the login session."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time

from fastapi import HTTPException, Request

from . import db

# scrypt needs 32 MB and a CPU core for each check. Two at a time keeps a burst of sign-ins from
# exhausting the memory of a small VM or container.
_scrypt_slots = threading.BoundedSemaphore(2)

ROLES = ("admin", "operator")  # operator: everything except users, mail, network and updates


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 15, 8, 1
    with _scrypt_slots:
        dk = hashlib.scrypt(pw.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        with _scrypt_slots:
            test = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                                  maxmem=64 * 1024 * 1024, dklen=len(bytes.fromhex(dk)))
        return hmac.compare_digest(test, bytes.fromhex(dk))
    except (ValueError, TypeError):
        return False


def user_count() -> int:
    return db.q1("SELECT COUNT(*) AS n FROM users")["n"]


def create_user(username: str, password: str, *, name: str = "", email: str = "", role: str = "admin",
                lang: str = "") -> int:
    username = username.strip().lower()
    if not username or len(password) < 8 or role not in ROLES:
        raise ValueError("invalid")
    return db.run("INSERT INTO users(username,name,email,password_hash,role,lang,created) VALUES(?,?,?,?,?,?,?)",
                  username, name.strip(), email.strip(), hash_password(password), role, lang, time.time())


def find_user(who: str):
    """By username or email. The username wins: somebody else can enter it as their email address."""
    who = who.strip().lower()
    return db.q1("SELECT * FROM users WHERE username=? OR lower(email)=? ORDER BY username=? DESC, id LIMIT 1",
                 who, who, who) if who else None


def authenticate(username: str, password: str):
    row = find_user(username)
    # Without an account the same work is done, so the response time does not show which names exist.
    if verify_password(password, row["password_hash"] if row else "scrypt$32768$8$1$00$" + "00" * 32) and row:
        db.run("UPDATE users SET last_login=? WHERE id=?", time.time(), row["id"])
        return row
    return None


class RateLimit:
    """At most `limit` attempts per client address in `window` seconds. In memory: the app runs as one process."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(ip: str) -> str:
        """An IPv6 client can pick any address in its /64, so that whole network counts as one."""
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return ip
        return str(ipaddress.ip_network((ip, 64), strict=False)) if address.version == 6 else ip

    def allow(self, ip: str) -> bool:
        """Count an attempt; False when the address is over the limit (that attempt is not counted)."""
        key = self._key(ip)
        now = time.monotonic()
        with self._lock:
            for k in [k for k, v in self._hits.items() if v[-1] <= now - self.window]:
                del self._hits[k]
            hits = [t for t in self._hits.get(key, []) if t > now - self.window]
            if len(hits) >= self.limit:
                return False
            self._hits[key] = [*hits, now]
            return True

    def reset(self, ip: str) -> None:
        with self._lock:
            self._hits.pop(self._key(ip), None)


LOGIN_LIMIT = RateLimit(10, 300)  # per client address
RESET_LIMIT = RateLimit(5, 900)


def _password_mark(user) -> str:
    """Ties a session to the password it was opened with."""
    return hashlib.sha256(user["password_hash"].encode()).hexdigest()[:20]


def sign_in(request: Request, user_id: int) -> None:
    """Start (or, after a password change, renew) the session of a user."""
    user = db.q1("SELECT * FROM users WHERE id=?", user_id)
    request.session["uid"] = user["id"]
    request.session["pw"] = _password_mark(user)


def current_user(request: Request):
    """The signed-in user. A new password ends every session opened with the old one, and a cookie
    of a deleted account never matches a later account that got the same id."""
    uid = request.session.get("uid")
    if not uid:
        return None
    user = db.q1("SELECT * FROM users WHERE id=?", uid)
    if user is None or not hmac.compare_digest(str(request.session.get("pw", "")), _password_mark(user)):
        return None
    return user


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


def check_csrf(request: Request, token: str | None) -> None:
    if not token or not hmac.compare_digest(str(token).encode(), request.session.get("csrf", "").encode()):
        raise HTTPException(status_code=403, detail="csrf")


class LoginRequired(Exception):
    pass


class OnboardingRequired(Exception):
    """An administrator signed in with the generated password and has not finished the first-run wizard."""


def require_user(request: Request):
    user = current_user(request)
    if user is None:
        raise LoginRequired()
    if (user["role"] == "admin" and request.method == "GET" and request.url.path != "/welcome"
            and not request.url.path.startswith("/api/") and db.get_setting("onboarding")):
        raise OnboardingRequired()
    return user


def require_admin(request: Request):
    user = require_user(request)
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    return user


def create_reset_token(user_id: int) -> str:
    tok = secrets.token_urlsafe(32)
    db.run("DELETE FROM password_resets WHERE expires < ?", time.time())
    db.run("INSERT INTO password_resets(token,user_id,expires) VALUES(?,?,?)", tok, user_id, time.time() + 3600)
    return tok


def use_reset_token(tok: str, new_password: str) -> bool:
    row = db.q1("SELECT * FROM password_resets WHERE token=? AND expires > ?", tok, time.time())
    if not row or len(new_password) < 8:
        return False
    db.run("UPDATE users SET password_hash=? WHERE id=?", hash_password(new_password), row["user_id"])
    db.run("DELETE FROM password_resets WHERE user_id=?", row["user_id"])
    return True
