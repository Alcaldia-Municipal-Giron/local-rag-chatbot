import secrets
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import documents
from app.auth.service import create_user, issue_tokens
from app.db.database import get_connection
from app.main import app
from app.rag.embedding_service import generar_embedding
from app.rag.vector_store import delete_document, search


class MainRouteProtectionTests(unittest.TestCase):
    def test_public_health_and_private_upload_and_docs(self):
        filename = f"unauthorized_{secrets.token_hex(6)}.txt"
        file_path = Path("data/documents") / filename
        with TestClient(app, base_url="http://localhost") as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(
                client.get("/docs", follow_redirects=False).status_code, 303
            )
            self.assertEqual(
                client.get("/redoc", follow_redirects=False).status_code, 303
            )
            self.assertEqual(client.get("/openapi.json").status_code, 401)
            response = client.post(
                "/documents/upload",
                files={"file": (filename, b"not authorized", "text/plain")},
            )
            self.assertEqual(response.status_code, 401)
        self.assertFalse(file_path.exists())

    def test_authorized_upload_still_indexes_for_vector_search(self):
        filename = f"authorized_{secrets.token_hex(6)}.txt"
        username = f"uploader_{secrets.token_hex(6)}"
        content = "La verificación de autenticación subió este archivo de prueba."
        original_dir = documents.DOCUMENTS_DIR
        original_metadata = documents.METADATA_FILE
        user_id = None
        document_id = None
        try:
            with tempfile.TemporaryDirectory() as temporary:
                documents.DOCUMENTS_DIR = Path(temporary)
                documents.METADATA_FILE = Path(temporary) / "metadata.json"
                user = create_user(username, secrets.token_urlsafe(24), "uploader")
                user_id = user["id"]
                token = issue_tokens(user_id)["access_token"]
                with TestClient(app, base_url="http://localhost") as client:
                    response = client.post(
                        "/documents/upload",
                        files={"file": (filename, content.encode(), "text/plain")},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                self.assertEqual(response.status_code, 200, response.text)
                document_id = response.json()["document_id"]
                self.assertGreater(response.json()["chunks_processed"], 0)
                with get_connection() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            SELECT COUNT(*), MIN(vector_dims(embedding))
                            FROM chunks WHERE document_id = %s
                            """,
                            (document_id,),
                        )
                        count, dimensions = cursor.fetchone()
                self.assertGreater(count, 0)
                self.assertEqual(dimensions, 1024)
                found = search(
                    generar_embedding(content).tolist(),
                    top_k=1,
                    filenames=[filename],
                )
                self.assertEqual(found[0]["document_id"], document_id)
                self.assertLess(found[0]["distance"], 0.01)
        finally:
            documents.DOCUMENTS_DIR = original_dir
            documents.METADATA_FILE = original_metadata
            if document_id is not None:
                delete_document(document_id)
            if user_id is not None:
                with get_connection() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "DELETE FROM auth_users WHERE id = %s", (user_id,)
                        )


if __name__ == "__main__":
    unittest.main()
