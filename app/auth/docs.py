from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.api.routes.auth import login_error
from app.auth.service import (
    ACCESS_LIFETIME,
    InvalidCredentials,
    InvalidToken,
    TooManyAttempts,
    authenticate,
    current_user,
    issue_tokens,
    revoke_token,
)


router = APIRouter(include_in_schema=False)
COOKIE_NAME = "rag_docs_session"
NO_STORE = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _secure_cookie(request: Request) -> bool:
    return request.url.scheme == "https" or request.url.hostname not in {
        "localhost", "127.0.0.1"
    }


def _docs_admin(request: Request) -> dict:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise InvalidToken()
    user = current_user(token)
    if user["role"] != "admin":
        raise InvalidToken()
    return user


@router.get("/docs/login")
def docs_login_form():
    return HTMLResponse(
        """<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acceso a la documentación</title>
<h1>Acceso de administrador</h1>
<form method="post" action="/docs/login">
<label>Usuario <input name="username" autocomplete="username" required maxlength="64"></label>
<label>Contraseña <input name="password" type="password" autocomplete="current-password" required maxlength="128"></label>
<button type="submit">Entrar</button>
</form></html>""",
        headers={
            **NO_STORE,
            "Content-Security-Policy": "default-src 'none'; form-action 'self'",
        },
    )


@router.post("/docs/login")
def docs_login(
    request: Request,
    username: str = Form(min_length=3, max_length=64),
    password: str = Form(min_length=1, max_length=128),
):
    try:
        user = authenticate(
            username, password,
            request.client.host if request.client else "unknown",
            required_role="admin",
        )
    except (InvalidCredentials, TooManyAttempts) as error:
        raise login_error(error) from None
    tokens = issue_tokens(user["id"])
    response = RedirectResponse("/docs", status_code=303, headers=NO_STORE)
    response.set_cookie(
        key=COOKIE_NAME,
        value=tokens["access_token"],
        max_age=int(ACCESS_LIFETIME.total_seconds()),
        httponly=True,
        secure=_secure_cookie(request),
        samesite="strict",
        path="/",
    )
    return response


@router.post("/docs/logout")
def docs_logout(request: Request):
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(status_code=403, detail="Origen no permitido.")
    token = request.cookies.get(COOKIE_NAME)
    if token:
        revoke_token(token)
    response = RedirectResponse("/docs/login", status_code=303, headers=NO_STORE)
    response.delete_cookie(key=COOKIE_NAME, path="/")
    return response


@router.get("/docs")
def swagger_docs(request: Request):
    try:
        _docs_admin(request)
    except InvalidToken:
        return RedirectResponse("/docs/login", status_code=303, headers=NO_STORE)
    response = get_swagger_ui_html(
        openapi_url="/openapi.json", title="Local RAG Chatbot - API"
    )
    response.headers.update(NO_STORE)
    return response


@router.get("/redoc")
def redoc_docs(request: Request):
    try:
        _docs_admin(request)
    except InvalidToken:
        return RedirectResponse("/docs/login", status_code=303, headers=NO_STORE)
    response = get_redoc_html(
        openapi_url="/openapi.json", title="Local RAG Chatbot - ReDoc"
    )
    response.headers.update(NO_STORE)
    return response


@router.get("/openapi.json")
def openapi_schema(request: Request):
    try:
        _docs_admin(request)
    except InvalidToken:
        raise HTTPException(status_code=401, detail="Autenticación requerida.") from None
    return JSONResponse(request.app.openapi(), headers=NO_STORE)
