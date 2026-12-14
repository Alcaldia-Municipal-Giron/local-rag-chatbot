# Chatbot documental local

API en Python y FastAPI para hacer preguntas sobre archivos propios. Al subir un documento, la aplicación extrae su texto, lo divide en partes y guarda sus embeddings en PostgreSQL con pgvector. Para responder, busca las partes pertinentes y usa Ollama en el equipo local.

Este repositorio contiene el **backend**. La interfaz web que has usado para chatear es un proyecto aparte.

## Instalación en Windows

Sigue estos pasos en orden. Si ya tienes PostgreSQL, pgvector o la base de datos preparados, omite los pasos de creación correspondientes.

### 1. Instala los programas necesarios

- [Python 3.12 para Windows](https://www.python.org/downloads/release/python-31210/). Durante la instalación, habilita el lanzador **py**.
- [Git para Windows](https://git-scm.com/download/win).
- [PostgreSQL para Windows](https://www.postgresql.org/download/windows/). Selecciona la versión **17**, conserva el puerto **5432** y guarda la contraseña que el instalador te pida para el usuario **postgres**.
- [Ollama para Windows](https://ollama.com/download/windows).
- [pgvector 0.8.6](https://github.com/pgvector/pgvector/blob/v0.8.6/README.md#windows), instalado para **PostgreSQL 17**.

**Instalación de pgvector 0.8.6 en el servidor Windows:** esto copia la extensión a PostgreSQL 17. Después habrá que activarla dentro de la base **local_rag** en el paso 3. Si pgvector ya está instalado para PostgreSQL 17, omite la compilación.

1. Confirma que PostgreSQL 17 de 64 bits está instalado en **C:\Program Files\PostgreSQL\17**. Si usaste otra carpeta, cambia **PGROOT** en los comandos siguientes.
2. Instala [Visual Studio Build Tools](https://learn.microsoft.com/en-us/cpp/build/building-on-the-command-line?view=msvc-170#download-and-install-the-tools) y marca la carga **Desarrollo de escritorio con C++** (compilador MSVC y Windows SDK). Git también debe estar instalado.
3. En el menú Inicio de Windows, busca **x64 Native Tools Command Prompt for VS**, haz clic derecho y elige **Ejecutar como administrador**. Usa esa consola de **CMD**, no PowerShell. Comprueba que reconoce el compilador y la instalación de PostgreSQL:

~~~bat
where cl
where nmake
set "PGROOT=C:\Program Files\PostgreSQL\17"
"%PGROOT%\bin\pg_config.exe" --version
dir "%PGROOT%\include\server\postgres.h"
~~~

**pg_config** debe indicar PostgreSQL 17 y **postgres.h** debe existir. Si no, revisa la ruta de **PGROOT** y que tu instalación de PostgreSQL incluya los archivos de desarrollo.

4. En la misma consola de administrador, descarga la versión usada por este proyecto, compílala e instálala:

~~~bat
cd /d "%TEMP%"
git clone --branch v0.8.6 --depth 1 https://github.com/pgvector/pgvector.git pgvector-0.8.6
cd pgvector-0.8.6
nmake /F Makefile.win
nmake /F Makefile.win install
~~~

5. Confirma que la instalación dejó los archivos en PostgreSQL 17:

~~~bat
dir "%PGROOT%\lib\vector.dll"
dir "%PGROOT%\share\extension\vector.control"
~~~

Si **cl** o **nmake** no se reconocen, vuelve al paso 3 y comprueba las herramientas C++. Si aparece **Access is denied**, abre la consola como administrador. Si falta **postgres.h**, corrige **PGROOT** o la instalación de PostgreSQL. Consulta los [errores de instalación de pgvector para Windows](https://github.com/pgvector/pgvector/blob/v0.8.6/README.md#installation-notes---windows) si persiste el problema.

Comprueba en **Servicios de Windows** que **postgresql-x64-17** esté en ejecución antes de continuar.

### 2. Descarga el proyecto

Abre **PowerShell** y ejecuta:

~~~powershell
git clone https://github.com/Manvepa/local-rag-chatbot.git
cd local-rag-chatbot
~~~

Si ya tienes la carpeta del proyecto, ábrela en PowerShell y continúa desde allí.

### 3. Prepara PostgreSQL (solo en una instalación nueva)

Abre la consola de PostgreSQL desde PowerShell. Cuando te lo pida, escribe la contraseña del usuario **postgres**:

~~~powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -p 5432 -U postgres -d postgres
~~~

Dentro de **psql**, ejecuta cada línea por separado:

~~~sql
CREATE ROLE rag_user LOGIN;
\password rag_user
CREATE DATABASE local_rag OWNER rag_user;
\connect local_rag
CREATE EXTENSION IF NOT EXISTS vector;
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
\quit
~~~

El comando **\password** pide dos veces una contraseña nueva para **rag_user** sin mostrarla. Recuérdala para el paso 5. La consulta debe mostrar **vector** con la versión **0.8.6**. Si **local_rag** ya existía pero aún no tenía la extensión, entra como **postgres** a esa base y ejecuta las dos líneas anteriores de **CREATE EXTENSION** y **SELECT**.

De vuelta en PowerShell, crea las tablas con el usuario de la aplicación:

~~~powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -p 5432 -U rag_user -d local_rag -f database.sql
~~~

Este paso se hace **una sola vez**. Si la base **local_rag** ya contiene las tablas **documents** y **chunks**, no vuelvas a crear el usuario, la base ni las tablas.

### 4. Instala las dependencias de Python

Desde la carpeta del proyecto, en PowerShell:

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
~~~

Los comandos usan el Python del entorno virtual sin necesidad de activarlo.

### 5. Configura la conexión

Crea el archivo privado **.env** a partir del ejemplo y ábrelo. Si ya existe, no lo sobrescribas: ejecuta solo **notepad .env**.

~~~powershell
Copy-Item .env.example .env
notepad .env
~~~

Reemplaza el valor de **POSTGRES_PASSWORD** por la contraseña que elegiste para **rag_user**. El ejemplo ya usa **127.0.0.1:5432** y la base **local_rag**. No publiques el archivo **.env** ni incluyas contraseñas en el README.

### 6. Descarga el modelo de Ollama

Con Ollama abierto en Windows, ejecuta en PowerShell:

~~~powershell
ollama pull qwen2.5-coder:3b-instruct
~~~

Si Ollama no está en ejecución, inicia **ollama serve** en otra terminal y déjala abierta.

### 7. Activa la autenticación

Ejecuta el esquema de usuarios y sesiones en la misma base **local_rag**. Este archivo no modifica **documents** ni **chunks**:

~~~powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -h 127.0.0.1 -p 5432 -U rag_user -d local_rag -f auth.sql
~~~

Crea el primer administrador. El comando pide la contraseña dos veces sin mostrarla ni guardarla en el historial de la terminal:

~~~powershell
.\.venv\Scripts\python.exe -m app.auth.bootstrap_admin --username admin
~~~

Usa una contraseña propia de **12 a 128 caracteres**. Si ya existe un administrador, no repitas este paso: un admin puede registrar nuevos usuarios desde **POST /auth/users**. Los roles disponibles son **admin** (documentación, usuarios y carga) y **uploader** (solo carga).

### 8. Inicia y prueba la API

Desde la carpeta del proyecto:

~~~powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
~~~

La primera ejecución puede tardar porque descarga el modelo de embeddings **BAAI/bge-m3**. Cuando el servidor termine de iniciar:

1. Abre **http://127.0.0.1:8000/health**; debe mostrar **{"status":"ok"}**.
2. Abre **http://127.0.0.1:8000/docs/login** e inicia sesión como administrador para abrir la documentación. **/docs**, **/redoc** y **/openapi.json** no muestran su contenido sin esa sesión.
3. En Swagger, ejecuta **POST /auth/login** con el mismo usuario y contraseña. Copia el valor **access_token**, pulsa **Authorize** y pega solo el token. Esto habilita los endpoints administrativos en Swagger.
4. Para una prueba rápida, crea en el Escritorio un archivo **prueba.txt** con la frase «La actividad de prueba benefició a 12 estudiantes». En **POST /documents/upload**, pulsa **Try it out**, selecciona ese archivo y luego **Execute**. Puedes indicar **source_label** para identificar la plataforma o fuente. La respuesta debe incluir **saved: true** y **chunks_processed** mayor que cero.
5. En **POST /chat**, usa un identificador de sesión y pregunta por ese dato:

~~~json
{
  "session_id": "prueba-1",
  "message": "¿A cuántos estudiantes benefició la actividad de prueba?"
}
~~~

Si subes otro archivo, pregunta por un dato concreto de ese archivo. La respuesta llega progresivamente. Para comprobar la base directamente, entra con **rag_user** mediante **psql** y consulta:

~~~sql
SELECT d.filename, COUNT(c.id) AS fragmentos
FROM documents d
LEFT JOIN chunks c ON c.document_id = d.id
GROUP BY d.id, d.filename
ORDER BY d.id DESC
LIMIT 5;
~~~

## Estado actual

- Carga de archivos **.txt, .md, .pdf y .docx** de hasta **50 MB**, con detección de duplicados por SHA-256.
- Extracción de texto, división en fragmentos y embeddings **BGE-M3** de **1024 dimensiones**.
- Almacenamiento y búsqueda vectorial en **PostgreSQL 17 + pgvector**.
- Chat RAG con Ollama, respuestas progresivas, historial y preguntas de aclaración cuando hay varias fuentes o falta información.
- API pública para salud y chat; carga de documentos y documentación protegidas por usuarios y roles.
- Contraseñas Argon2id, límite de intentos de login, tokens con expiración, renovación con rotación y cierre de sesión.

Los archivos originales y las etiquetas de fuente se guardan en **data/**; los fragmentos y embeddings, en PostgreSQL. Los documentos aportan información al chat, pero no entrenan el modelo.

## Uso de las cuentas

- **POST /auth/login** entrega un token de acceso de **15 minutos** y uno de renovación de **7 días**. Para cargar documentos desde la interfaz web separada, esta debe enviar **Authorization: Bearer <access_token>**. Hasta que la interfaz incorpore el login, su carga de archivos recibirá **401**; el chat público sigue funcionando.
- **POST /auth/refresh** recibe **refresh_token** y entrega dos tokens nuevos. Los anteriores dejan de funcionar; una sesión no puede renovarse más allá de **30 días** desde su creación. **POST /auth/logout** revoca la sesión usando el token de acceso en **Authorization** o el token de renovación en el cuerpo.
- **GET /auth/me** muestra la cuenta activa. Solo un **admin** puede usar **POST /auth/users** y **PATCH /auth/users/{user_id}/active** para crear o desactivar cuentas. Desactivar una cuenta revoca sus sesiones.
- No hay registro público. El primer administrador se crea con el comando del paso 7. Las contraseñas no se guardan en texto plano; los tokens solo se guardan como hashes en PostgreSQL.

No pongas tokens en URL, código ni logs. En un servidor, publica la API únicamente mediante **HTTPS**. Si usas el PostgreSQL del **compose.yaml** anterior, configura el puerto **5433** en **.env** y ejecuta **auth.sql** también en esa base; las mismas rutas de autenticación funcionan.

## Límites actuales

Los PDF escaneados y el texto dentro de imágenes no pasan por OCR. Sube archivos con texto seleccionable. La interfaz web no está incluida en este repositorio. **compose.yaml** conserva una configuración anterior de Docker; la instalación descrita aquí usa PostgreSQL nativo y no necesita Docker.
