import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from psycopg.errors import UniqueViolation

from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.db.database import get_connection


ACCESS_LIFETIME = timedelta(minutes=15)
REFRESH_LIFETIME = timedelta(days=7)
MAX_SESSION_LIFETIME = timedelta(days=30)
LOGIN_WINDOW = timedelta(minutes=15)
MAX_FAILURES = 5
USERNAME_PATTERN = re.compile(r"[a-z0-9._-]{3,64}\Z")
ROLES = {"admin", "uploader"}


class InvalidCredentials(Exception):
    pass


class TooManyAttempts(Exception):
    pass


class InvalidToken(Exception):
    pass


def normalize_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME_PATTERN.fullmatch(name):
        raise ValueError("Nombre de usuario inválido.")
    return name


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _new_token() -> str:
    return secrets.token_urlsafe(48)


def _lock_limits(cursor, keys: list[str], now: datetime) -> list[tuple]:
    for key in sorted(keys):
        cursor.execute(
            """
            INSERT INTO auth_login_limits (key, attempts, window_started_at)
            VALUES (%s, 0, %s) ON CONFLICT (key) DO NOTHING
            """,
            (key, now),
        )
    cursor.execute(
        """
        SELECT key, attempts, window_started_at, blocked_until
        FROM auth_login_limits WHERE key = ANY(%s)
        ORDER BY key FOR UPDATE
        """,
        (keys,),
    )
    return cursor.fetchall()


def _record_failure(cursor, limits: list[tuple], now: datetime) -> None:
    for key, attempts, started_at, blocked_until in limits:
        if started_at <= now - LOGIN_WINDOW or (
            blocked_until is not None and blocked_until <= now
        ):
            attempts = 0
            started_at = now
        attempts += 1
        blocked_until = now + LOGIN_WINDOW if attempts >= MAX_FAILURES else None
        cursor.execute(
            """
            UPDATE auth_login_limits
            SET attempts = %s, window_started_at = %s, blocked_until = %s
            WHERE key = %s
            """,
            (attempts, started_at, blocked_until, key),
        )


def authenticate(
    username: str, password: str, client_ip: str, required_role: str | None = None
) -> dict:
    try:
        name = normalize_username(username)
    except ValueError:
        raise InvalidCredentials() from None
    keys = [f"ip:{client_ip[:64]}", f"user:{name}"]
    now = datetime.now(timezone.utc)
    result = None
    with get_connection() as connection:
        with connection.cursor() as cursor:
            limits = _lock_limits(cursor, keys, now)
            if any(until is not None and until > now for _, _, _, until in limits):
                raise TooManyAttempts()
            cursor.execute(
                """
                SELECT id, username, password_hash, role, is_active
                FROM auth_users WHERE username = %s
                """,
                (name,),
            )
            row = cursor.fetchone()
            valid = verify_password(password, row[2] if row else None)
            if not row or not valid or not row[4] or (
                required_role is not None and row[3] != required_role
            ):
                _record_failure(cursor, limits, now)
            else:
                cursor.execute(
                    "DELETE FROM auth_login_limits WHERE key = ANY(%s)", (keys,)
                )
                if needs_rehash(row[2]):
                    cursor.execute(
                        "UPDATE auth_users SET password_hash = %s WHERE id = %s",
                        (hash_password(password), row[0]),
                    )
                result = {"id": row[0], "username": row[1], "role": row[3]}
    if result is None:
        raise InvalidCredentials()
    return result


def create_user(username: str, password: str, role: str = "uploader") -> dict:
    name = normalize_username(username)
    if role not in ROLES:
        raise ValueError("Rol inválido.")
    password_digest = hash_password(password)
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO auth_users (username, password_hash, role)
                    VALUES (%s, %s, %s) RETURNING id
                    """,
                    (name, password_digest, role),
                )
                user_id = cursor.fetchone()[0]
    except UniqueViolation:
        raise ValueError("Ese nombre de usuario ya está registrado.") from None
    return {"id": user_id, "username": name, "role": role}


def issue_tokens(user_id: int) -> dict:
    access = _new_token()
    refresh = _new_token()
    now = datetime.now(timezone.utc)
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO auth_sessions
                    (user_id, access_hash, refresh_hash,
                     access_expires_at, refresh_expires_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    user_id, _token_hash(access), _token_hash(refresh),
                    now + ACCESS_LIFETIME, now + REFRESH_LIFETIME,
                ),
            )
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": int(ACCESS_LIFETIME.total_seconds()),
    }


def current_user(access_token: str) -> dict:
    if not 40 <= len(access_token) <= 256 or not access_token.isascii():
        raise InvalidToken()
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT u.id, u.username, u.role, s.id
                FROM auth_sessions s
                JOIN auth_users u ON u.id = s.user_id
                WHERE s.access_hash = %s
                  AND s.access_expires_at > CURRENT_TIMESTAMP
                  AND s.revoked_at IS NULL AND u.is_active
                """,
                (_token_hash(access_token),),
            )
            row = cursor.fetchone()
    if row is None:
        raise InvalidToken()
    return {"id": row[0], "username": row[1], "role": row[2], "session_id": row[3]}


def rotate_tokens(refresh_token: str) -> dict:
    if not 40 <= len(refresh_token) <= 256 or not refresh_token.isascii():
        raise InvalidToken()
    new_access = _new_token()
    new_refresh = _new_token()
    now = datetime.now(timezone.utc)
    rotated = False
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT s.id, s.refresh_expires_at, s.revoked_at,
                       u.is_active, s.created_at
                FROM auth_sessions s
                JOIN auth_users u ON u.id = s.user_id
                WHERE s.refresh_hash = %s FOR UPDATE OF s
                """,
                (_token_hash(refresh_token),),
            )
            row = cursor.fetchone()
            if (
                row and row[1] > now and row[2] is None and row[3]
                and row[4] + MAX_SESSION_LIFETIME > now
            ):
                cursor.execute(
                    """
                    UPDATE auth_sessions
                    SET access_hash = %s, refresh_hash = %s,
                        access_expires_at = %s, refresh_expires_at = %s
                    WHERE id = %s
                    """,
                    (
                        _token_hash(new_access), _token_hash(new_refresh),
                        now + ACCESS_LIFETIME,
                        min(now + REFRESH_LIFETIME, row[4] + MAX_SESSION_LIFETIME),
                        row[0],
                    ),
                )
                rotated = True
    if not rotated:
        raise InvalidToken()
    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "expires_in": int(ACCESS_LIFETIME.total_seconds()),
    }


def revoke_token(token: str, kind: str = "access") -> bool:
    if kind not in {"access", "refresh"} or not 40 <= len(token) <= 256:
        return False
    if not token.isascii():
        return False
    column = "access_hash" if kind == "access" else "refresh_hash"
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE auth_sessions SET revoked_at = CURRENT_TIMESTAMP
                WHERE {column} = %s AND revoked_at IS NULL
                """,
                (_token_hash(token),),
            )
            return cursor.rowcount > 0


def set_user_active(user_id: int, active: bool, actor_id: int) -> bool:
    if user_id == actor_id and not active:
        raise ValueError("No puedes desactivar tu propia cuenta.")
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE auth_users SET is_active = %s WHERE id = %s RETURNING id",
                (active, user_id),
            )
            found = cursor.fetchone() is not None
            if found and not active:
                cursor.execute(
                    """
                    UPDATE auth_sessions SET revoked_at = CURRENT_TIMESTAMP
                    WHERE user_id = %s AND revoked_at IS NULL
                    """,
                    (user_id,),
                )
    return found
