from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from app.auth.dependencies import authenticated_user, bearer, require_roles
from app.auth.service import (
    InvalidCredentials,
    InvalidToken,
    TooManyAttempts,
    authenticate,
    create_user,
    issue_tokens,
    revoke_token,
    rotate_tokens,
    set_user_active,
)


router = APIRouter(prefix="/auth", tags=["Autenticación"])


class LoginInput(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RefreshInput(BaseModel):
    refresh_token: str = Field(min_length=40, max_length=256)


class LogoutInput(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=40, max_length=256)


class NewUserInput(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=128)
    role: Literal["admin", "uploader"] = "uploader"


class ActiveInput(BaseModel):
    is_active: bool


def login_error(error: Exception) -> HTTPException:
    if isinstance(error, TooManyAttempts):
        return HTTPException(
            status_code=429,
            detail="Demasiados intentos. Inténtalo más tarde.",
            headers={"Retry-After": "900", "Cache-Control": "no-store"},
        )
    return HTTPException(
        status_code=401,
        detail="Credenciales inválidas.",
        headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
    )


@router.post("/login")
def login(payload: LoginInput, request: Request, response: Response):
    try:
        user = authenticate(
            payload.username, payload.password,
            request.client.host if request.client else "unknown",
        )
    except (InvalidCredentials, TooManyAttempts) as error:
        raise login_error(error) from None
    response.headers["Cache-Control"] = "no-store"
    return issue_tokens(user["id"])


@router.post("/refresh")
def refresh(payload: RefreshInput, response: Response):
    try:
        response.headers["Cache-Control"] = "no-store"
        return rotate_tokens(payload.refresh_token)
    except InvalidToken:
        raise HTTPException(
            status_code=401, detail="Sesión inválida o vencida."
        ) from None


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: LogoutInput | None = None,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    if credentials is not None:
        revoke_token(credentials.credentials)
    elif payload and payload.refresh_token:
        revoke_token(payload.refresh_token, kind="refresh")
    else:
        raise HTTPException(status_code=401, detail="Autenticación requerida.")


@router.get("/me")
def me(user: dict = Depends(authenticated_user)):
    return {"id": user["id"], "username": user["username"], "role": user["role"]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
def register_user(
    payload: NewUserInput,
    _admin: dict = Depends(require_roles("admin")),
):
    try:
        return create_user(payload.username, payload.password, payload.role)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@router.patch("/users/{user_id}/active")
def change_user_state(
    user_id: int,
    payload: ActiveInput,
    admin: dict = Depends(require_roles("admin")),
):
    try:
        found = set_user_active(user_id, payload.is_active, admin["id"])
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    if not found:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    return {"id": user_id, "is_active": payload.is_active}
