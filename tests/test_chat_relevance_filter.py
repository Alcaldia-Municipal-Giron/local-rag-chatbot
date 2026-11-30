from app.services import chat_service


def test_chat_solo_envia_fragmentos_dentro_del_umbral(monkeypatch):
    historial = []
    mensajes_ollama = []

    monkeypatch.setattr(
        chat_service,
        "agregar_mensaje",
        lambda session_id, mensaje: historial.append(mensaje),
    )
    monkeypatch.setattr(
        chat_service,
        "obtener_historial",
        lambda session_id: historial.copy(),
    )
    monkeypatch.setattr(
        chat_service,
        "recuperar_contexto",
        lambda pregunta, top_k: [
            {"text": "Evidencia cercana.", "distance": 0.49},
            {"text": "Evidencia en el límite.", "distance": 0.50},
            {"text": "Fragmento ajeno.", "distance": 0.51},
        ],
    )

    def generar_respuesta_simulada(messages):
        mensajes_ollama.extend(messages)
        return iter(["Respuesta respaldada."])

    monkeypatch.setattr(
        chat_service,
        "generar_respuesta_ollama",
        generar_respuesta_simulada,
    )

    eventos = list(chat_service.preparar_stream_chat("sesion-prueba", "Consulta"))

    contexto_enviado = mensajes_ollama[0]["content"]
    assert "Evidencia cercana." in contexto_enviado
    assert "Evidencia en el límite." in contexto_enviado
    assert "Fragmento ajeno." not in contexto_enviado
    assert any("Respuesta respaldada." in evento for evento in eventos)


def test_chat_rechaza_si_todos_los_fragmentos_superan_el_umbral(monkeypatch):
    historial = []

    monkeypatch.setattr(
        chat_service,
        "agregar_mensaje",
        lambda session_id, mensaje: historial.append(mensaje),
    )
    monkeypatch.setattr(
        chat_service,
        "obtener_historial",
        lambda session_id: historial.copy(),
    )
    monkeypatch.setattr(
        chat_service,
        "recuperar_contexto",
        lambda pregunta, top_k: [
            {"text": "Fragmento lejano.", "distance": 0.51},
        ],
    )

    def no_generar_respuesta(messages):
        raise AssertionError("No debe invocar Ollama sin contexto relevante")

    monkeypatch.setattr(
        chat_service,
        "generar_respuesta_ollama",
        no_generar_respuesta,
    )

    eventos = list(chat_service.preparar_stream_chat("sesion-prueba", "Consulta"))

    assert any(chat_service.MENSAJE_SIN_CONTEXTO in evento for evento in eventos)
    assert not any("Fragmento lejano." in evento for evento in eventos)
