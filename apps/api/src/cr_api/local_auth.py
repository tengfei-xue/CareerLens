"""Password hashing, recovery codes, captcha challenges, and Redis auth state."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont
from redis import Redis as SyncRedis
from redis.asyncio import Redis
from redis.exceptions import RedisError

from cr_api.rate_limit import hashed_key

CAPTCHA_TTL_SECONDS = 5 * 60
CAPTCHA_LENGTH = 4
CAPTCHA_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LOGIN_FAILURE_THRESHOLD = 2
LOGIN_FAILURE_TTL_SECONDS = 15 * 60

USERNAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")
CAPTCHA_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
CAPTCHA_CODE_PATTERN = re.compile(r"^[A-Z2-9]{4}$")
RECOVERY_CODE_PATTERN = re.compile(r"^CLRS-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
_CONSUME = """
local value = redis.call('GET', KEYS[1])
if value then redis.call('DEL', KEYS[1]) end
return value
"""
_BUMP_FAILURE = """
local count = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[1])
return count
"""


# 浏览器会话鉴权的共享工具：本地登录与受控本机身份共用。
AUTH_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

SESSION_COOKIE = "__Host-cr-session"
LOCAL_SESSION_COOKIE = "cr-session"
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "lax", "path": "/"}
LOCAL_COOKIE_OPTIONS = {"secure": False, "httponly": True, "samesite": "lax", "path": "/"}

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def trusted_url(value: str, *, allow_insecure_loopback: bool):
    """Parse a URL, allowing plain HTTP only for explicit local loopback use."""
    url = urlsplit(value)
    secure = url.scheme == "https" and bool(url.hostname)
    loopback = (
        allow_insecure_loopback
        and url.scheme == "http"
        and (url.hostname or "").lower() in _LOOPBACK_HOSTS
    )
    if url.username is not None or url.fragment or not (secure or loopback):
        raise ValueError("Authentication requires a trusted HTTPS URL")
    return url


def auth_cookie_config(allow_insecure_loopback: bool) -> tuple[str, dict]:
    """Use host-locked secure cookies except for explicitly allowed loopback HTTP."""
    if allow_insecure_loopback:
        return LOCAL_SESSION_COOKIE, LOCAL_COOKIE_OPTIONS
    return SESSION_COOKIE, COOKIE_OPTIONS


def is_trusted_origin(origin: str | None, request_url: str) -> bool:
    """Accept loopback origins and the API's own origin; no fixed web_origin needed."""
    if not origin:
        return False
    parsed = urlsplit(origin)
    if parsed.username is not None or parsed.fragment or parsed.scheme not in {"http", "https"}:
        return False
    if (parsed.hostname or "").lower() in _LOOPBACK_HOSTS:
        return True
    request = urlsplit(request_url)
    return parsed.netloc.lower() == request.netloc.lower()


def request_cookie_config(scheme: str, hostname: str) -> tuple[str, dict]:
    """Secure host-locked cookies over HTTPS; plain cookies only for loopback HTTP."""
    if scheme == "https" or (hostname or "").lower() not in _LOOPBACK_HOSTS:
        return SESSION_COOKIE, COOKIE_OPTIONS
    return LOCAL_SESSION_COOKIE, LOCAL_COOKIE_OPTIONS


def read_session_cookie(cookies) -> str:
    return cookies.get(SESSION_COOKIE, "") or cookies.get(LOCAL_SESSION_COOKIE, "")


def load_or_create_local_auth_secret(redis_url: str) -> bytes:
    """Load the disposable captcha-signing secret; losing it only invalidates captchas."""
    key = "cr:local-auth:captcha-secret"
    try:
        client = SyncRedis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            value = client.get(key)
            if value is None:
                value = secrets.token_urlsafe(32).encode("ascii")
                if not client.set(key, value, nx=True):
                    value = client.get(key) or value
            return value
        finally:
            client.close()
    except RedisError:
        return secrets.token_urlsafe(32).encode("ascii")


def read_legacy_recovery_secret(redis_url: str) -> bytes:
    """Read, but never replace, the pre-0112 Redis key used by existing recovery hashes."""
    key = "cr:local-auth:secret"
    try:
        client = SyncRedis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            value = client.get(key)
        finally:
            client.close()
    except (RedisError, ValueError) as exc:
        raise RuntimeError("Legacy recovery key is unavailable") from exc
    if not isinstance(value, bytes) or len(value) < 32:
        raise RuntimeError("Legacy recovery key is unavailable")
    return value


class CaptchaStore(Protocol):
    async def issue_captcha(self) -> CaptchaChallenge: ...

    async def consume_captcha(self, captcha_id: str, captcha_code: str) -> bool: ...

    async def requires_captcha(self, username: str, client_ip: str) -> bool: ...

    async def record_login_failure(self, username: str, client_ip: str) -> bool: ...

    async def clear_login_failures(self, username: str, client_ip: str) -> None: ...


@dataclass(frozen=True)
class CaptchaChallenge:
    captcha_id: str
    answer: str = field(repr=False)
    image: str
    expires_at: datetime


def normalize_username(value: str) -> str | None:
    normalized = value.strip().lower()
    return normalized if USERNAME_PATTERN.fullmatch(normalized) else None


def password_problem(value: str) -> str | None:
    if len(value) < 8:
        return "too_short"
    if len(value.encode("utf-8")) > 256:
        return "too_long"
    return None


def hash_password(password: str) -> str:
    salt = secrets.token_urlsafe(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("ascii"),
        n=16384,
        r=8,
        p=1,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )
    return f"scrypt$16384$8$1${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if (scheme, n, r, p) != ("scrypt", "16384", "8", "1"):
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("ascii"),
            n=16384,
            r=8,
            p=1,
            dklen=32,
            maxmem=64 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), expected)


def generate_recovery_code() -> str:
    raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(12))
    return f"CLRS-{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def normalize_recovery_code(value: str) -> str | None:
    compact = re.sub(r"[\s-]+", "", value).upper()
    if len(compact) == 16 and compact.startswith("CLRS"):
        formatted = f"CLRS-{compact[4:8]}-{compact[8:12]}-{compact[12:16]}"
        return formatted if RECOVERY_CODE_PATTERN.fullmatch(formatted) else None
    formatted = value.strip().upper()
    return formatted if RECOVERY_CODE_PATTERN.fullmatch(formatted) else None


def hash_recovery_code(secret: bytes, recovery_code: str) -> str:
    normalized = normalize_recovery_code(recovery_code)
    if normalized is None:
        raise ValueError("Invalid recovery code")
    return hmac.new(secret, f"recovery-v1:{normalized}".encode(), hashlib.sha256).hexdigest()


def _captcha_digest(secret: bytes, captcha_id: str, answer: str) -> str:
    message = f"captcha-v1:{captcha_id}:{answer}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def _captcha_key(captcha_id: str) -> str:
    return f"cr:auth:captcha:{hashlib.sha256(captcha_id.encode()).hexdigest()}"


def _failure_key(kind: str, subject: str) -> str:
    return hashed_key(f"cr:auth:login-failure-{kind}", subject)


def _text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    return value.decode() if isinstance(value, bytes) else str(value)


def render_captcha(code: str) -> str:
    width, height = 132, 48
    random = secrets.SystemRandom()
    image = Image.new("RGB", (width, height), (247, 249, 252))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=30)
    except TypeError:
        font = ImageFont.load_default()
    for index, character in enumerate(code):
        color = (random.randint(20, 75), random.randint(35, 95), random.randint(70, 135))
        draw.text(
            (12 + index * 29 + random.randint(-2, 2), random.randint(4, 10)),
            character,
            font=font,
            fill=color,
        )
    for _ in range(5):
        draw.line(
            (
                random.randint(0, width),
                random.randint(0, height),
                random.randint(0, width),
                random.randint(0, height),
            ),
            fill=(random.randint(140, 205), random.randint(150, 215), random.randint(170, 225)),
            width=1,
        )
    for _ in range(90):
        draw.point(
            (random.randint(0, width - 1), random.randint(0, height - 1)),
            fill=(random.randint(120, 210), random.randint(120, 210), random.randint(120, 210)),
        )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


class LocalAuthStore:
    def __init__(self, redis: Redis, secret: bytes):
        self.redis = redis
        self.secret = secret

    async def issue_captcha(self) -> CaptchaChallenge:
        captcha_id = secrets.token_urlsafe(18)
        answer = "".join(secrets.choice(CAPTCHA_ALPHABET) for _ in range(CAPTCHA_LENGTH))
        stored = await self.redis.set(
            _captcha_key(captcha_id),
            _captcha_digest(self.secret, captcha_id, answer),
            ex=CAPTCHA_TTL_SECONDS,
            nx=True,
        )
        if not stored:
            raise RuntimeError("Could not reserve a captcha")
        return CaptchaChallenge(
            captcha_id=captcha_id,
            answer=answer,
            image=render_captcha(answer),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=CAPTCHA_TTL_SECONDS),
        )

    async def consume_captcha(self, captcha_id: str, captcha_code: str) -> bool:
        if not CAPTCHA_ID_PATTERN.fullmatch(captcha_id):
            return False
        stored = await self.redis.eval(_CONSUME, 1, _captcha_key(captcha_id))
        if stored is None:
            return False
        normalized = captcha_code.strip().upper()
        if not CAPTCHA_CODE_PATTERN.fullmatch(normalized):
            return False
        expected = _captcha_digest(self.secret, captcha_id, normalized)
        return hmac.compare_digest(_text(stored), expected)

    async def requires_captcha(self, username: str, client_ip: str) -> bool:
        values = await self.redis.mget(
            _failure_key("user", username.strip().lower()),
            _failure_key("ip", client_ip),
        )
        return any(int(_text(value) or "0") >= LOGIN_FAILURE_THRESHOLD for value in values)

    async def record_login_failure(self, username: str, client_ip: str) -> bool:
        counts = []
        for key in (
            _failure_key("user", username.strip().lower()),
            _failure_key("ip", client_ip),
        ):
            counts.append(
                int(await self.redis.eval(_BUMP_FAILURE, 1, key, LOGIN_FAILURE_TTL_SECONDS))
            )
        return max(counts) >= LOGIN_FAILURE_THRESHOLD

    async def clear_login_failures(self, username: str, client_ip: str) -> None:
        await self.redis.delete(
            _failure_key("user", username.strip().lower()),
            _failure_key("ip", client_ip),
        )


__all__ = [
    "CAPTCHA_ALPHABET",
    "CAPTCHA_LENGTH",
    "CAPTCHA_TTL_SECONDS",
    "LOGIN_FAILURE_THRESHOLD",
    "CaptchaChallenge",
    "CaptchaStore",
    "LocalAuthStore",
    "generate_recovery_code",
    "hash_password",
    "hash_recovery_code",
    "normalize_recovery_code",
    "normalize_username",
    "password_problem",
    "render_captcha",
    "verify_password",
]
