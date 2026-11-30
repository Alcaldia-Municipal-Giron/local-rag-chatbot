
import json

from app.services import chat_service


# Comprueba que un fallo de Ollama no guarde una respuesta parcial.
def test_error_ollama_no_guarda_respuesta_parcial(monkeypatch):
    historial = []

    # Aísla el historial para no modificar los archivos reales.
    def agregar_mensaje_simulado(session_id, mensaje):
        historial.append(mensaje.copy())

    def obtener_historial_simulado(session_id):
        return historial.copy()

    # Simula que el RAG encontró contexto documental suficiente.
    def recuperar_contexto_simulado(pregunta, top_k):
        return [
            {
                "distance": 0.20,
                "content": "Información documental de prueba.",
            }
        ]

    # Simula que Ollama entrega un fragmento y después falla.
    def generar_respuesta_simulada(messages):
        yield "Respuesta parcial"
        raise chat_service.OllamaServiceError(
            "Fallo simulado de Ollama"
        )

    monkeypatch.setattr(
        chat_service,
        "agregar_mensaje",
        agregar_mensaje_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "obtener_historial",
        obtener_historial_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "recuperar_contexto",
        recuperar_contexto_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "construir_contexto",
        lambda resultados: "Información documental de prueba.",
    )
    monkeypatch.setattr(
        chat_service,
        "generar_respuesta_ollama",
        generar_respuesta_simulada,
    )

    # Prepara y consume el flujo SSE.
    flujo = chat_service.preparar_stream_chat(
        session_id="prueba-error-ollama",
        mensaje="Pregunta de prueba",
    )

    eventos = []

    for bloque in flujo:
        evento = None
        datos = []

        for linea in bloque.strip().splitlines():
            if linea.startswith("event:"):
                evento = linea[len("event:"):].strip()
            elif linea.startswith("data:"):
                datos.append(linea[len("data:"):].strip())

        if evento is not None and datos:
            eventos.append(
                {
                    "event": evento,
                    "data": json.loads("\n".join(datos)),
                }
            )

    # El fragmento se transmitió antes de que ocurriera el fallo.
    tokens = [
        evento["data"]["content"]
        for evento in eventos
        if evento["event"] == "token"
    ]
    assert "".join(tokens) == "Respuesta parcial"

    # El servicio debe informar del error y no declarar éxito.
    errores = [
        evento["data"]
        for evento in eventos
        if evento["event"] == "error"
    ]
    assert len(errores) == 1
    assert errores[0]["code"] == "GENERATION_FAILED"
    assert not any(
        evento["event"] == "done"
        for evento in eventos
    )

    # El historial debe conservar al usuario, nunca el fragmento parcial.
    assert any(
        mensaje["role"] == "user"
        and mensaje["content"] == "Pregunta de prueba"
        for mensaje in historial
    )
    assert not any(
        mensaje["role"] == "assistant"
        and mensaje["content"] == "Respuesta parcial"
        for mensaje in historial
    )

    
# Comprueba que un fallo al guardar la respuesta emita un error SSE.
def test_error_al_guardar_respuesta_no_emite_done(monkeypatch):
    historial = []

    # Guarda el mensaje del usuario, pero simula un fallo al guardar
    # la respuesta del asistente.
    def agregar_mensaje_simulado(session_id, mensaje):
        if mensaje["role"] == "assistant":
            raise OSError("Fallo simulado al guardar el historial")

        historial.append(mensaje.copy())

    def obtener_historial_simulado(session_id):
        return historial.copy()

    # Simula que el RAG encontró contexto suficiente.
    def recuperar_contexto_simulado(pregunta, top_k):
        return [
            {
                "distance": 0.20,
                "content": "Información documental de prueba.",
            }
        ]

    # Simula una generación exitosa de Ollama.
    def generar_respuesta_simulada(messages):
        yield "Respuesta completa"

    monkeypatch.setattr(
        chat_service,
        "agregar_mensaje",
        agregar_mensaje_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "obtener_historial",
        obtener_historial_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "recuperar_contexto",
        recuperar_contexto_simulado,
    )
    monkeypatch.setattr(
        chat_service,
        "construir_contexto",
        lambda resultados: "Información documental de prueba.",
    )
    monkeypatch.setattr(
        chat_service,
        "generar_respuesta_ollama",
        generar_respuesta_simulada,
    )

    # Prepara y consume el flujo SSE.
    flujo = chat_service.preparar_stream_chat(
        session_id="prueba-error-guardado",
        mensaje="Pregunta de prueba",
    )

    eventos = []

    for bloque in flujo:
        evento = None
        datos = []

        for linea in bloque.strip().splitlines():
            if linea.startswith("event:"):
                evento = linea[len("event:"):].strip()
            elif linea.startswith("data:"):
                datos.append(linea[len("data:"):].strip())

        if evento is not None and datos:
            eventos.append(
                {
                    "event": evento,
                    "data": json.loads("\n".join(datos)),
                }
            )

    # El texto se transmitió, pero no pudo guardarse.
    tokens = [
        evento["data"]["content"]
        for evento in eventos
        if evento["event"] == "token"
    ]
    assert "".join(tokens) == "Respuesta completa"

    # Debe notificarse el fallo de persistencia.
    errores = [
        evento["data"]
        for evento in eventos
        if evento["event"] == "error"
    ]
    assert len(errores) == 1
    assert errores[0]["code"] == "HISTORY_SAVE_FAILED"

    # El flujo no debe anunciar una finalización exitosa.
    assert not any(
        evento["event"] == "done"
        for evento in eventos
    )

    # El mensaje del usuario sí quedó registrado; la respuesta fallida no.
    assert len(historial) == 1
    assert historial[0]["role"] == "user"
    assert historial[0]["content"] == "Pregunta de prueba"
