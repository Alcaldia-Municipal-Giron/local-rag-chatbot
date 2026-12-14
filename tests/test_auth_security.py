import hashlib
import secrets
import unittest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.routes.auth import router as auth_router
from app.auth.dependencies import require_roles
from app.auth.docs import router as docs_router
from app.auth.service import create_user
from app.db.database import get_connection


class AuthSecurityTests(unittest.TestCase):
    def test_roles_sessions_docs_and_throttling(self):
        suffix = secrets.token_hex(6)
        admin_name = f"admin_{suffix}"
        uploader_name = f"uploader_{suffix}"
        ghost_name = f"ghost_{suffix}"
        admin_password = secrets.token_urlsafe(24)
        uploader_password = secrets.token_urlsafe(24)
        created_ids = []
        try:
            admin = create_user(admin_name, admin_password, "admin")
            created_ids.append(admin["id"])
            uploader = create_user(uploader_name, uploader_password, "uploader")
            created_ids.append(uploader["id"])

            with get_connection() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT password_hash FROM auth_users WHERE id = %s",
                        (uploader["id"],),
                    )
                    stored_hash = cursor.fetchone()[0]
            self.assertTrue(stored_hash.startswith("$argon2id$"))
            self.assertNotEqual(stored_hash, uploader_password)

            app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
            app.include_router(auth_router)
            app.include_router(docs_router)

            @app.post("/protected-upload")
            def protected_upload(
                _user: dict = Depends(require_roles("admin", "uploader"))
            ):
                return {"saved": True}

            with TestClient(app, base_url="http://localhost") as client:
                self.assertEqual(
                    client.get("/docs", follow_redirects=False).status_code, 303
                )
                self.assertEqual(
                    client.get("/redoc", follow_redirects=False).status_code, 303
                )
                self.assertEqual(client.get("/openapi.json").status_code, 401)
                self.assertEqual(client.post("/protected-upload").status_code, 401)
                self.assertEqual(
                    client.post(
                        "/auth/users",
                        json={
                            "username": ghost_name,
                            "password": secrets.token_urlsafe(24),
                        },
                    ).status_code,
                    401,
                )

                bad = client.post(
                    "/auth/login",
                    json={"username": uploader_name, "password": "incorrect"},
                )
                self.assertEqual(bad.status_code, 401)
                signed_in = client.post(
                    "/auth/login",
                    json={"username": uploader_name, "password": uploader_password},
                )
                self.assertEqual(signed_in.status_code, 200)
                self.assertEqual(signed_in.headers["cache-control"], "no-store")
                tokens = signed_in.json()
                bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
                self.assertEqual(client.get("/auth/me", headers=bearer).status_code, 200)
                self.assertEqual(
                    client.post("/protected-upload", headers=bearer).status_code, 200
                )
                self.assertEqual(
                    client.post(
                        "/auth/users",
                        headers=bearer,
                        json={
                            "username": f"denied_{suffix}",
                            "password": secrets.token_urlsafe(24),
                        },
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.post(
                        "/docs/login",
                        data={"username": uploader_name, "password": uploader_password},
                        follow_redirects=False,
                    ).status_code,
                    401,
                )

                admin_login = client.post(
                    "/auth/login",
                    json={"username": admin_name, "password": admin_password},
                )
                self.assertEqual(admin_login.status_code, 200)
                admin_bearer = {
                    "Authorization": f"Bearer {admin_login.json()['access_token']}"
                }
                self.assertEqual(
                    client.post(
                        "/auth/users",
                        headers=admin_bearer,
                        json={
                            "username": f"new_{suffix}",
                            "password": secrets.token_urlsafe(24),
                            "role": "uploader",
                        },
                    ).status_code,
                    201,
                )
                with get_connection() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT id FROM auth_users WHERE username = %s",
                            (f"new_{suffix}",),
                        )
                        created_ids.append(cursor.fetchone()[0])

                self.assertEqual(
                    client.post(
                        "/docs/login",
                        data={"username": admin_name, "password": admin_password},
                        follow_redirects=False,
                    ).status_code,
                    303,
                )
                self.assertEqual(client.get("/docs").status_code, 200)
                self.assertEqual(client.get("/redoc").status_code, 200)
                self.assertEqual(client.get("/openapi.json").status_code, 200)
                self.assertEqual(
                    client.post(
                        "/docs/logout",
                        headers={"Origin": "http://localhost"},
                        follow_redirects=False,
                    ).status_code,
                    303,
                )
                self.assertEqual(
                    client.get("/docs", follow_redirects=False).status_code, 303
                )

                refreshed = client.post(
                    "/auth/refresh",
                    json={"refresh_token": tokens["refresh_token"]},
                )
                self.assertEqual(refreshed.status_code, 200)
                new_tokens = refreshed.json()
                self.assertEqual(client.get("/auth/me", headers=bearer).status_code, 401)
                self.assertEqual(
                    client.post(
                        "/auth/refresh",
                        json={"refresh_token": tokens["refresh_token"]},
                    ).status_code,
                    401,
                )
                new_bearer = {
                    "Authorization": f"Bearer {new_tokens['access_token']}"
                }
                self.assertEqual(
                    client.get("/auth/me", headers=new_bearer).status_code, 200
                )
                self.assertEqual(
                    client.post("/auth/logout", headers=new_bearer).status_code, 204
                )
                self.assertEqual(
                    client.get("/auth/me", headers=new_bearer).status_code, 401
                )

                reinstate = client.post(
                    "/auth/login",
                    json={"username": uploader_name, "password": uploader_password},
                )
                self.assertEqual(reinstate.status_code, 200)
                active_bearer = {
                    "Authorization": f"Bearer {reinstate.json()['access_token']}"
                }
                with get_connection() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            UPDATE auth_sessions
                            SET access_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second'
                            WHERE access_hash = %s
                            """,
                            (
                                hashlib.sha256(
                                    reinstate.json()["access_token"].encode("ascii")
                                ).hexdigest(),
                            ),
                        )
                self.assertEqual(
                    client.get("/auth/me", headers=active_bearer).status_code, 401
                )
                renewed = client.post(
                    "/auth/refresh",
                    json={"refresh_token": reinstate.json()["refresh_token"]},
                )
                self.assertEqual(renewed.status_code, 200)
                active_bearer = {
                    "Authorization": f"Bearer {renewed.json()['access_token']}"
                }
                with get_connection() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            UPDATE auth_sessions
                            SET refresh_expires_at = CURRENT_TIMESTAMP - INTERVAL '1 second'
                            WHERE refresh_hash = %s
                            """,
                            (
                                hashlib.sha256(
                                    renewed.json()["refresh_token"].encode("ascii")
                                ).hexdigest(),
                            ),
                        )
                self.assertEqual(
                    client.post(
                        "/auth/refresh",
                        json={"refresh_token": renewed.json()["refresh_token"]},
                    ).status_code,
                    401,
                )
                self.assertEqual(
                    client.patch(
                        f"/auth/users/{uploader['id']}/active",
                        headers=admin_bearer,
                        json={"is_active": False},
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    client.get("/auth/me", headers=active_bearer).status_code, 401
                )
                self.assertEqual(
                    client.post(
                        "/auth/login",
                        json={
                            "username": f"{admin_name}' OR '1'='1",
                            "password": admin_password,
                        },
                    ).status_code,
                    401,
                )

                for _ in range(5):
                    self.assertEqual(
                        client.post(
                            "/auth/login",
                            json={
                                "username": ghost_name,
                                "password": secrets.token_urlsafe(16),
                            },
                        ).status_code,
                        401,
                    )
                self.assertEqual(
                    client.post(
                        "/auth/login",
                        json={
                            "username": ghost_name,
                            "password": secrets.token_urlsafe(16),
                        },
                    ).status_code,
                    429,
                )
        finally:
            with get_connection() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM auth_users WHERE id = ANY(%s)", (created_ids,)
                    )
                    cursor.execute(
                        """
                        DELETE FROM auth_login_limits
                        WHERE key = ANY(%s)
                        """,
                        (
                            [
                                "ip:testclient",
                                f"user:{admin_name}",
                                f"user:{uploader_name}",
                                f"user:{ghost_name}",
                            ],
                        ),
                    )


if __name__ == "__main__":
    unittest.main()
