from app.services import chat_service
from app.rag.context_selector import recortar_seccion, secciones_por_encabezado
from app.services.guidance_service import (
    MENSAJE_ORIENTACION,
    elegir_documento,
    fuentes_mencionadas,
    pregunta_pendiente,
)


def configurar_chat(monkeypatch, recuperar, etiquetas):
    historial = []
    consultas = []
    prompts = []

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
    monkeypatch.setattr(chat_service, "cargar_etiquetas", lambda: etiquetas)

    def recuperar_simulado(pregunta, top_k, filenames=None):
        consultas.append((pregunta, top_k, filenames))
        resultados = recuperar(pregunta)
        if filenames:
            return [r for r in resultados if r.get("filename") in filenames]
        return resultados

    def generar_simulado(messages):
        prompts.append(messages)
        return iter(["Respuesta documental."])

    monkeypatch.setattr(chat_service, "recuperar_contexto", recuperar_simulado)
    monkeypatch.setattr(chat_service, "generar_respuesta_ollama", generar_simulado)
    return historial, consultas, prompts


def test_pregunta_ambigua_ofrece_fuentes_y_continua_con_la_elegida(monkeypatch):
    resultados = [
        {"text": "Procedimiento GAIA", "distance": 0.30, "filename": "gaia.pdf"},
        {"text": "Procedimiento KRONOS", "distance": 0.32, "filename": "kronos.pdf"},
    ]
    historial, consultas, prompts = configurar_chat(
        monkeypatch,
        lambda pregunta: resultados,
        {"gaia.pdf": "GAIA", "kronos.pdf": "KRONOS"},
    )

    aclaracion = "".join(chat_service.preparar_stream_chat("sesion", "Cambiar contraseña"))
    assert "GAIA" in aclaracion and "KRONOS" in aclaracion
    assert "¿A cuál plataforma o documento" in aclaracion
    assert not prompts

    respuesta = "".join(chat_service.preparar_stream_chat("sesion", "KRONOS"))
    assert consultas[-1] == (
        "Cambiar contraseña KRONOS", chat_service.CANDIDATOS_RAG, ["kronos.pdf"]
    )
    assert "Respuesta documental." in respuesta
    assert "Procedimiento KRONOS" in prompts[0][0]["content"]
    assert "Procedimiento GAIA" not in prompts[0][0]["content"]
    assert historial[-1]["content"] == "Respuesta documental."


def test_sin_resultados_pide_reformular_la_pregunta(monkeypatch):
    def recuperar(pregunta):
        if "GAIA" not in pregunta:
            return []
        return [{"text": "Recuperación GAIA", "distance": 0.30, "filename": "gaia.pdf"}]

    _, consultas, prompts = configurar_chat(
        monkeypatch, recuperar, {"gaia.pdf": "GAIA"}
    )

    orientacion = "".join(chat_service.preparar_stream_chat("sesion", "Cambiar contraseña"))
    assert chat_service.MENSAJE_ORIENTACION in orientacion
    assert not prompts

    "".join(chat_service.preparar_stream_chat("sesion", "Cambiar contraseña en GAIA"))
    assert consultas[-1][0] == "Cambiar contraseña en GAIA"
    assert "Recuperación GAIA" in prompts[0][0]["content"]


def test_solicitud_breve_en_varios_manuales_pide_tipo_sin_ollama(monkeypatch):
    resultados = [
        {"text": "Panel de funcionario", "distance": 0.49,
         "filename": "funcionario.pdf", "document_id": 1},
        {"text": "Recuperación de artista", "distance": 0.498,
         "filename": "artista.pdf", "document_id": 2},
    ]
    historial, consultas, prompts = configurar_chat(
        monkeypatch,
        lambda pregunta: resultados,
        {"funcionario.pdf": "GAIA", "artista.pdf": "GAIA"},
    )
    historial.extend([
        {"role": "user", "content": "¿Cómo instalo Python en Windows?"},
        {"role": "assistant", "content": MENSAJE_ORIENTACION},
    ])

    eventos = "".join(chat_service.preparar_stream_chat("sesion", "Cambiar contraseña"))

    assert consultas[-1][0] == "Cambiar contraseña"
    assert "GAIA" in eventos
    assert "tipo de usuario o cuenta" in eventos
    assert historial[-1]["pending_query"] == "Cambiar contraseña en GAIA"
    assert not prompts

    "".join(chat_service.preparar_stream_chat("sesion", "Artista"))
    assert consultas[-1][0] == "Cambiar contraseña en GAIA Artista"
    assert consultas[-1][2] == ["funcionario.pdf", "artista.pdf"]
    assert [item["role"] for item in prompts[0][1:]] == ["user"]
    assert prompts[0][-1]["content"] == "Cambiar contraseña en GAIA Artista"


def test_fuente_explicita_no_pide_aclaracion(monkeypatch):
    resultados = [
        {"text": "Pasos GAIA", "distance": 0.30, "filename": "gaia.pdf"},
        {"text": "Pasos KRONOS", "distance": 0.31, "filename": "kronos.pdf"},
    ]
    _, _, prompts = configurar_chat(
        monkeypatch,
        lambda pregunta: resultados,
        {"gaia.pdf": "GAIA", "kronos.pdf": "KRONOS"},
    )

    respuesta = "".join(
        chat_service.preparar_stream_chat("sesion", "Cambiar contraseña en GAIA")
    )
    assert "Respuesta documental." in respuesta
    assert "Pasos GAIA" in prompts[0][0]["content"]
    assert "Pasos KRONOS" not in prompts[0][0]["content"]


def test_respuesta_antigua_del_modelo_se_convierte_en_orientacion(monkeypatch):
    historial, _, _ = configurar_chat(
        monkeypatch,
        lambda pregunta: [
            {"text": "Dato relacionado", "distance": 0.30, "filename": "gaia.pdf"}
        ],
        {"gaia.pdf": "GAIA"},
    )
    monkeypatch.setattr(
        chat_service,
        "generar_respuesta_ollama",
        lambda messages: iter([
            "No encontré información suficiente en los ",
            "documentos para responder esta pregunta.",
        ]),
    )

    eventos = "".join(chat_service.preparar_stream_chat("sesion", "Pregunta"))

    assert MENSAJE_ORIENTACION in eventos
    assert chat_service.MENSAJE_ANTERIOR_SIN_CONTEXTO not in eventos
    assert historial[-1]["content"] == MENSAJE_ORIENTACION


def test_nueva_pregunta_no_se_mezcla_con_la_anterior():
    historial = [
        {"role": "user", "content": "Pregunta anterior"},
        {"role": "assistant", "content": MENSAJE_ORIENTACION},
        {"role": "user", "content": "¿Cómo se registra un artista en GAIA?"},
    ]
    assert pregunta_pendiente(historial, historial[-1]["content"]) is None
    historial[-1]["content"] = "Cambiar contraseña"
    assert pregunta_pendiente(historial, historial[-1]["content"]) is None


def test_registro_turistico_distingue_manuales_y_aisla_la_seccion(monkeypatch):
    resultados = [
        {
            "text": "Enviar registro para el artista.\n"
                    "11. Registrar un nuevo prestador de servicios turísticos\n"
                    "Paso 1: Autorización.\nPaso 2: Datos del lugar.\n"
                    "Paso 3: Fotos.\nPaso 4: Cuenta de acceso.\n"
                    "12. Descargar información\nFicha técnica del artista.",
            "distance": 0.307,
            "filename": "Manual_Usuario_Gaia_Administrativo.docx",
            "document_id": 1,
        },
        {
            "text": "4.3. Registrarte como Artista\n"
                    "Selecciona Enviar registro para el artista.\n"
                    "4.4. Registrarte como Turismo\n"
                    "Datos del lugar para tu sitio turístico.\n"
                    "Fotos del lugar y cuenta de acceso.",
            "distance": 0.353,
            "filename": "Manual_Usuario_Artista_Turismo.docx",
            "document_id": 2,
        },
        {
            "text": "16. Glosario\nDefiniciones de los campos.",
            "distance": 0.402,
            "filename": "Manual_Usuario_Artista_Turismo.docx",
            "document_id": 2,
        },
    ]
    etiquetas = {r["filename"]: "GAIA" for r in resultados}
    historial, consultas, prompts = configurar_chat(
        monkeypatch, lambda pregunta: resultados, etiquetas
    )
    pregunta = "¿Cómo se registra un Sitio turístico?"
    aclaracion = "".join(chat_service.preparar_stream_chat("sesion", pregunta))
    assert "1. Manual Usuario Gaia Administrativo" in aclaracion
    assert "2. Manual Usuario Artista Turismo" in aclaracion
    assert not prompts
    assert historial[-1]["pending_documents"] == [
        "Manual_Usuario_Gaia_Administrativo.docx",
        "Manual_Usuario_Artista_Turismo.docx",
    ]

    respuesta = "".join(chat_service.preparar_stream_chat("sesion", "2"))
    assert consultas[-1][0] == pregunta
    assert consultas[-1][2] == ["Manual_Usuario_Artista_Turismo.docx"]
    assert "4.4. Registrarte como Turismo" in respuesta
    assert "4.3. Registrarte como Artista" not in respuesta
    assert "Enviar registro para el artista" not in respuesta
    assert "Manual Usuario Gaia Administrativo" not in respuesta
    assert "no especifican el paso final de envío" in respuesta
    assert not prompts


def test_recorte_de_seccion_no_arrastra_el_paso_de_otro_rol():
    fragmento = (
        "Enviar registro para el artista.\n"
        "11. Registrar un nuevo prestador de servicios turísticos\n"
        "Paso 1: Datos del lugar para el sitio turístico.\n"
        "12. Descargar información\nFicha técnica del artista."
    )
    recortado = recortar_seccion(
        fragmento, "¿Cómo se registra un sitio turístico?"
    )
    assert recortado.startswith("11. Registrar un nuevo prestador")
    assert "Enviar registro para el artista" not in recortado
    assert "12. Descargar información" not in recortado


def test_respuesta_prestador_identifica_el_manual_de_turismo():
    opciones = [
        "Manual_Usuario_Gaia_Administrativo.docx",
        "Manual_Usuario_Artista_Turismo.docx",
    ]
    assert elegir_documento(
        "Soy prestador turístico", opciones, ["GAIA"],
        permitir_variantes=True,
    ) == opciones[1]


def test_recorte_no_convierte_un_paso_numerado_en_seccion():
    pasos = (
        "1. Accede al registro\n"
        "2. Completa tus datos\n"
        "3. Envía el registro"
    )
    assert recortar_seccion(pasos, "¿Cómo envío el registro?") == pasos


def test_aclaracion_contrasena_olvidada_entrega_solo_la_seccion_del_rol(monkeypatch):
    resultados = [
        {
            "text": "6. Recuperar tu contraseña\n"
                    "En la pantalla de inicio, selecciona ¿Olvidaste tu contraseña?.\n"
                    "Escribe el correo y selecciona Enviar código de verificación.\n"
                    "Introduce el código y selecciona Verificar código.\n"
                    "Escribe la nueva contraseña y selecciona Guardar nueva contraseña.\n"
                    "7. Cerrar sesión\nSelecciona Cerrar sesión.",
            "distance": 0.32,
            "filename": "Manual_Usuario_Artista_Turismo.docx",
        },
        {
            "text": "6. Recuperar tu contraseña\n"
                    "Desde el acceso administrativo, solicita un código de verificación.\n"
                    "Escribe el código para recuperar tu contraseña.\n"
                    "Confirma la nueva contraseña y guarda el cambio.\n"
                    "7. Cerrar sesión\nCierra la sesión administrativa.",
            "distance": 0.34,
            "filename": "Manual_Usuario_Administrativo.docx",
        },
    ]
    etiquetas = {r["filename"]: "GAIA" for r in resultados}
    historial, consultas, prompts = configurar_chat(
        monkeypatch, lambda pregunta: resultados, etiquetas
    )

    primera = "".join(chat_service.preparar_stream_chat("sesion", "Cambiar contraseña"))
    assert "tipo de usuario" in primera
    segunda = "".join(chat_service.preparar_stream_chat(
        "sesion", "Para prestador de sitio turístico"
    ))
    assert "¿La olvidaste" in segunda
    tercera = "".join(chat_service.preparar_stream_chat("sesion", "La olvidé"))

    assert consultas[-1][0].startswith("Recuperar contraseña en GAIA")
    assert "Para prestador de sitio turístico" in consultas[-1][0]
    assert "6. Recuperar tu contraseña" in tercera
    assert "Enviar código de verificación" in tercera
    assert "7. Cerrar sesión" not in tercera
    assert "acceso administrativo" not in tercera
    assert "enlace de recuperación" not in tercera
    assert historial[-1]["content"].startswith("Según «Manual Usuario Artista Turismo»")
    assert not prompts


def test_recuperacion_directa_funciona_con_otro_documento_y_titulo_sin_numero(monkeypatch):
    resultados = [{
        "text": "Recuperación de contraseña\n"
                "Abre la pantalla de acceso de ÓRBITA y pulsa Recuperar acceso.\n"
                "Escribe tu correo para recibir un código.\n"
                "Introduce el código y guarda la contraseña nueva.\n"
                "Preguntas frecuentes\nConsulta otras opciones de acceso.",
        "distance": 0.28,
        "filename": "Guia_Orbita.pdf",
    }]
    _, _, prompts = configurar_chat(
        monkeypatch, lambda pregunta: resultados, {"Guia_Orbita.pdf": "ÓRBITA"}
    )

    respuesta = "".join(chat_service.preparar_stream_chat(
        "sesion", "Olvidé mi contraseña en ÓRBITA"
    ))

    assert "Recuperación de contraseña" in respuesta
    assert "Preguntas frecuentes" not in respuesta
    assert not prompts


def test_recuperacion_sin_seccion_verificable_pide_el_apartado(monkeypatch):
    _, _, prompts = configurar_chat(
        monkeypatch,
        lambda pregunta: [{
            "text": "Puedes recuperar tu contraseña consultando el manual.",
            "distance": 0.30,
            "filename": "guia.pdf",
        }],
        {"guia.pdf": "ATLAS"},
    )

    respuesta = "".join(chat_service.preparar_stream_chat(
        "sesion", "Olvidé mi contraseña en ATLAS"
    ))

    assert "aportar el apartado con los pasos" in respuesta
    assert not prompts


def test_seccion_de_recuperacion_conserva_pasos_numerados_sin_puntuacion():
    resultado = {
        "text": "Recuperación de contraseña\n"
                "1. Abre la página de acceso\n"
                "2. Escribe el correo y solicita el código\n"
                "3. Introduce el código y guarda la contraseña nueva\n"
                "Preguntas frecuentes\n"
                "Consulta las opciones adicionales de acceso.",
        "filename": "Guia_Orbita.pdf",
    }

    secciones = secciones_por_encabezado([resultado], "recuperar contraseña")

    assert len(secciones) == 1
    assert "3. Introduce el código" in secciones[0][1]
    assert "Preguntas frecuentes" not in secciones[0][1]


def test_cambio_con_sesion_conserva_fuente_y_permite_cambiarla(monkeypatch):
    resultados = [
        {
            "text": "3.2 Recuperar la contraseña\n"
                    "Si olvidó su contraseña, use el código enviado al correo.\n"
                    "Seleccione Guardar nueva contraseña al finalizar.\n"
                    "3.3 Cerrar sesión\nCierre la sesión desde el menú.",
            "distance": 0.31,
            "filename": "Guia_Gaia.docx",
        },
        {
            "text": "4.2 Recuperación de contraseña\n"
                    "Si olvidó la contraseña, pida un enlace de recuperación.\n"
                    "Ingrese la nueva clave y pulse Cambiar contraseña.\n"
                    "4.3 Cierre de sesión\nSeleccione Cerrar sesión.",
            "distance": 0.33,
            "filename": "Guia_Kronos.docx",
        },
    ]
    etiquetas = {
        "Guia_Gaia.docx": "Plataforma de GAIA",
        "Guia_Kronos.docx": "Plataforma de Kronos",
    }
    historial, consultas, prompts = configurar_chat(
        monkeypatch, lambda pregunta: resultados, etiquetas
    )

    primera = "".join(chat_service.preparar_stream_chat(
        "sesion", "Quiero cambiar mi contraseña"
    ))
    assert "Plataforma de GAIA" in primera
    assert "Plataforma de Kronos" in primera

    segunda = "".join(chat_service.preparar_stream_chat(
        "sesion", "Plataforma de GAIA"
    ))
    assert "¿La olvidaste" in segunda
    assert consultas[-1][2] == ["Guia_Gaia.docx"]

    tercera = "".join(chat_service.preparar_stream_chat(
        "sesion", "Quiero cambiarla mientras aún pueda iniciar sesión"
    ))
    assert "No indican cómo cambiarla desde una sesión iniciada" in tercera
    assert consultas[-1][2] == ["Guia_Gaia.docx"]
    assert "GAIA" not in historial[-1]["pending_query"]
    assert not prompts

    cuarta = "".join(chat_service.preparar_stream_chat("sesion", "Kronos"))
    assert "No indican cómo cambiarla desde una sesión iniciada" in cuarta
    assert consultas[-1][2] == ["Guia_Kronos.docx"]
    assert not prompts


def test_nombre_corto_identifica_la_fuente_etiquetada():
    fuentes = ["Plataforma de GAIA", "Plataforma de Kronos"]
    assert fuentes_mencionadas("Kronos", fuentes) == ["Plataforma de Kronos"]
    assert fuentes_mencionadas("GAIA", fuentes) == ["Plataforma de GAIA"]


def test_cambio_con_sesion_documentado_cita_seccion_de_otro_sistema(monkeypatch):
    resultados = [{
        "text": "5. Cambiar la contraseña\n"
                "Con la sesión abierta, entra en tu perfil de AURORA.\n"
                "Escribe la contraseña actual y la nueva.\n"
                "Guarda el formulario para confirmar el cambio.\n"
                "6. Cerrar sesión\nSelecciona Salir del sistema.",
        "distance": 0.27,
        "filename": "Ayuda_Aurora.pdf",
    }]
    _, _, prompts = configurar_chat(
        monkeypatch, lambda pregunta: resultados,
        {"Ayuda_Aurora.pdf": "Plataforma de AURORA"},
    )

    respuesta = "".join(chat_service.preparar_stream_chat(
        "sesion", "Cómo cambiar contraseña mientras puedo iniciar sesión en AURORA"
    ))

    assert "5. Cambiar la contraseña" in respuesta
    assert "Con la sesión abierta" in respuesta
    assert "6. Cerrar sesión" not in respuesta
    assert not prompts
