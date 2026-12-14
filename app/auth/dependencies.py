from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.service import InvalidToken, current_user


bearer = HTTPBearer(auto_error=False)


def authenticated_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> dict:
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Autenticación requerida.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return current_user(credentials.credentials)
    except InvalidToken:
        raise HTTPException(
            status_code=401,
            detail="Sesión inválida o vencida.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def require_roles(*allowed: str):
    def check(user: dict = Depends(authenticated_user)) -> dict:
        if user["role"] not in allowed:
            raise HTTPException(status_code=403, detail="Acceso no autorizado.")
        return user

    return check
