from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
# Importacion de la ruta de Health.py
from app.api.routes.health import router as health_router
# Importación de la ruta de Chat.py
from app.api.routes.chat import router as chat_router
# Importación de la ruta de Documents.py
from app.api.routes.documents import router as documents_router, initialize_metadata
from app.api.routes.auth import router as auth_router
from app.auth.docs import router as protected_docs_router
from app.db.database import DatabaseConnectionError
# Importamos los Coors
from fastapi.middleware.cors import CORSMiddleware


# Crea la aplicación principal y configura la información básica de la API.
app = FastAPI(
    title="Local RAG Chatbot",
    description="API para un chatbot de IA con RAG ejecutado localmente.",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.exception_handler(DatabaseConnectionError)
async def database_unavailable(
    _request: Request, _error: DatabaseConnectionError
):
    return JSONResponse(
        status_code=503,
        content={"detail": "La base de datos no está disponible."},
    )

# Permite que el frontend se comunique con el backend durante el desarrollo.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization"],
)

# Registra en la metadata los documentos que ya existen físicamente.
initialize_metadata()

# Registra las rutas relacionadas con el estado de la aplicación.
app.include_router(health_router)

# Registra las rutas relacionadas con el chatbot.
app.include_router(chat_router)

# Registra las rutas relacionadas con los documentos.
app.include_router(documents_router)
app.include_router(auth_router)
app.include_router(protected_docs_router)

# Ruta raíz utilizada para comprobar que la API está disponible.
@app.get("/")
def inicio():
    return {"message": "Hola desde nuestro RAG"}
