import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError


# OWASP Argon2id minimum: 19 MiB, two passes and one lane.
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=19 * 1024,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))


def validate_password(password: str) -> None:
    if not 12 <= len(password) <= 128 or not password.strip():
        raise ValueError("La contraseña debe tener entre 12 y 128 caracteres.")


def hash_password(password: str) -> str:
    validate_password(password)
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    try:
        return _hasher.verify(stored_hash or _dummy_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)
