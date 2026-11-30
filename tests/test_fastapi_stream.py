
import json

import httpx


# Prueba de integración: verifica el contrato SSE de FastAPI.
def test_fastapi_stream():
    # Envía una pregunta al endpoint de chat.
    with httpx.stream(
        "POST",
        "http://127.0.0.1:8000/chat",
        json={
            "session_id": "prueba-fast-api-stream",
            "message": "¿Cuál es la composición química de la atmósfera de Júpiter?",
        },
        timeout=500.0,
    ) as respuesta:

        # Comprueba que FastAPI respondió correctamente.
        respuesta.raise_for_status()
        assert respuesta.status_code == 200

        # Verifica que FastAPI declaró el tipo de contenido SSE.
        content_type = respuesta.headers.get("content-type", "")
        assert content_type.startswith("text/event-stream"), (
            f"Tipo de contenido inesperado: {content_type}"
        )

        print("Respuesta de FastAPI:")
        print()

        contenido_completo = ""
        evento_actual = None
        datos_evento = []

        recibio_token = False
        recibio_done = False
        error_recibido = None

        # Procesa cada bloque SSE, separado por una línea vacía.
        def procesar_evento():
            nonlocal contenido_completo
            nonlocal recibio_token, recibio_done, error_recibido

            if evento_actual is None or not datos_evento:
                return

            datos = json.loads("\n".join(datos_evento))

            # Acumula únicamente el contenido de los eventos token.
            if evento_actual == "token":
                recibio_token = True
                contenido = datos.get("content", "")

                if contenido:
                    print(contenido, end="", flush=True)
                    contenido_completo += contenido

            # Registra la finalización normal del flujo.
            elif evento_actual == "done":
                recibio_done = True

            # Conserva los detalles de cualquier error SSE recibido.
            elif evento_actual == "error":
                error_recibido = datos

        # Lee las líneas y procesa cada evento completo.
        for linea in respuesta.iter_lines():

            if not linea:
                procesar_evento()
                evento_actual = None
                datos_evento = []
                continue

            if linea.startswith("event:"):
                evento_actual = linea[len("event:"):].strip()

            elif linea.startswith("data:"):
                datos_evento.append(linea[len("data:"):].strip())

        # Procesa el último evento si el flujo termina sin línea vacía.
        procesar_evento()

        print()

        # Un error SSE debe hacer fallar la prueba con información útil.
        assert error_recibido is None, (
            f"FastAPI emitió un error SSE: {error_recibido}"
        )

        # Comprueba que se recibió contenido y una finalización correcta.
        assert recibio_token, "No se recibió ningún evento token."
        assert contenido_completo, "La respuesta no contiene texto."
        assert recibio_done, "No se recibió el evento done."
        
        # Verifica que la pregunta fuera de contexto reciba la respuesta esperada.
        assert contenido_completo == (
            "Para orientarte mejor, dime a qué plataforma o documento te refieres "
            "y qué necesitas saber o hacer."
        ), f"Respuesta inesperada: {contenido_completo}"


# Permite ejecutar la prueba directamente con Python.
if __name__ == "__main__":
    test_fastapi_stream()
