"""Acceso del administrador: un único usuario definido por variables de entorno.

- ADMIN_EMAIL: usuario.
- ADMIN_PASSWORD_HASH: ``pbkdf2_sha256:iteraciones:sal:hash`` (sin «$», que Compose interpretaría) (ver ``python -m observatorio.auth``).
- ADMIN_SECRET: clave para firmar la sesión (aleatoria, larga).

La sesión es una cookie HttpOnly, Secure y SameSite=Strict firmada con HMAC. Las
peticiones que modifican algo exigen además la cabecera ``X-Requested-With``, que un
formulario de otra web no puede enviar.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from collections import defaultdict, deque
from getpass import getpass
from typing import Optional

from fastapi import HTTPException, Request

COOKIE = "obs_admin"
SESSION_SECONDS = 8 * 3600
CSRF_HEADER = "x-requested-with"
MAX_FAILURES = 5
FAILURE_WINDOW = 15 * 60
ITERATIONS = 390_000


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITERATIONS)
    return f"pbkdf2_sha256:{ITERATIONS}:{salt}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, expected = stored.split(":")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


def _secret() -> bytes:
    secret = os.environ.get("ADMIN_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Administración no configurada")
    return secret.encode()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(subject: str, now: Optional[float] = None) -> str:
    payload = _b64(json.dumps({"sub": subject, "exp": int((now or time.time()) + SESSION_SECONDS)}).encode())
    signature = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def read_token(token: str, now: Optional[float] = None) -> Optional[str]:
    try:
        payload, signature = token.split(".")
        expected = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        data = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if data.get("exp", 0) < (now or time.time()):
        return None
    return data.get("sub")


def configured() -> bool:
    return bool(os.environ.get("ADMIN_EMAIL") and os.environ.get("ADMIN_PASSWORD_HASH") and len(os.environ.get("ADMIN_SECRET", "")) >= 32)


def check_credentials(email: str, password: str) -> bool:
    expected_email = os.environ.get("ADMIN_EMAIL", "")
    stored = os.environ.get("ADMIN_PASSWORD_HASH", "")
    email_ok = hmac.compare_digest(email.strip().lower(), expected_email.strip().lower())
    password_ok = verify_password(password, stored)  # se calcula siempre: mismo tiempo de respuesta
    return bool(expected_email) and email_ok and password_ok


class LoginLimiter:
    """Máximo de intentos fallidos por IP en una ventana de tiempo."""

    def __init__(self, max_failures: int = MAX_FAILURES, window: int = FAILURE_WINDOW):
        self.max_failures = max_failures
        self.window = window
        self.failures: dict[str, deque] = defaultdict(deque)

    def _trim(self, ip: str, now: float) -> deque:
        q = self.failures[ip]
        while q and q[0] < now - self.window:
            q.popleft()
        return q

    def blocked(self, ip: str, now: Optional[float] = None) -> bool:
        return len(self._trim(ip, now or time.time())) >= self.max_failures

    def fail(self, ip: str, now: Optional[float] = None) -> None:
        self._trim(ip, now or time.time()).append(now or time.time())

    def reset(self, ip: str) -> None:
        self.failures.pop(ip, None)


def client_ip(request: Request) -> str:
    # nginx (en el bastión) pone la IP real; la API solo es accesible a través de él.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "desconocida")


def require_admin(request: Request) -> str:
    subject = read_token(request.cookies.get(COOKIE, ""))
    if not subject:
        raise HTTPException(401, "Sesión no iniciada o caducada")
    if request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != "panel":
        raise HTTPException(403, "Falta la cabecera X-Requested-With")
    return subject


if __name__ == "__main__":
    # Uso: python -m observatorio.auth  → pide la contraseña y escribe el hash para .env
    pw = sys.argv[1] if len(sys.argv) > 1 else getpass("Contraseña: ")
    print(hash_password(pw))
