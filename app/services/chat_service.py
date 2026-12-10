import json
import re
import time
from pathlib import Path

from app.rag.retriever import recuperar_contexto
from app.rag.context_builder import construir_contexto
from app.rag.context_selector import (
    respuesta_seccion_documental,
    secciones_por_encabezado,
    seleccionar_contexto_procedimental,
)
from app.services.conversation_service import (
    obtener_historial,
    agregar_mensaje,
)
from app.services.ollama_service import (
    generar_respuesta as generar_respuesta_ollama,
    OllamaServiceError,
)
from app.services.intent_service import (
    detectar_intencion,
    obtener_respuesta_intencion,
)
from app.services.guidance_service import (
    MENSAJE_ORIENTACION,
    aclaracion_documentos,
    aclaracion_fuente_no_disponible,
    aclaracion_fuentes,
    aclaracion_modo_contrasena,
    aclaracion_sesion_contrasena,
    aclaracion_tipo_usuario,
    archivos_de_referencia,
    cargar_etiquetas,
    documentos_cercanos,
    elegir_documento,
    evidencia_recuperacion,
    etiqueta_fuente,
    es_continuacion,
    es_pregunta_procedimental,
    fuentes_mencionadas,
    fuentes_relacionadas,
    modo_contrasena,
    normalizar,
    orientacion_dato_faltante,
    pregunta_pendiente,
    referencia_explicita,
    referencia_es_fuente,
    referencia_sin_evidencia,
    es_solicitud_breve,
    solo_indica_fuente,
)

# Conserva el umbral de distancia y la cantidad de fragmentos del RAG.
MAX_DISTANCE = 0.50
TOP_K = 3
CANDIDATOS_RAG = 12
MARGEN_FUENTES = 0.08
MARGEN_DOCUMENTOS = 0.06
MENSAJE_ANTERIOR_SIN_CONTEXTO = (
    "No encontré información suficiente en los documentos "
    "para responder esta pregunta."
)


# Convierte los eventos y sus datos al formato SSE.
def crear_evento_sse(evento: str, datos: dict) -> str:
    contenido = json.dumps(datos, ensure_ascii=False)
    return f"event: {evento}\ndata: {contenido}\n\n"


def transmitir_mensaje(respuesta: str):
    yield crear_evento_sse("token", {"content": respuesta})
    yield crear_evento_sse("done", {"message": "Respuesta completada"})


# Guarda la respuesta del asistente y devuelve el tiempo empleado.
def guardar_respuesta(
    session_id: str,
    respuesta: str,
    pending_query: str | None = None,
    pending_documents: list[str] | None = None,
) -> float:
    inicio_guardado = time.perf_counter()

    mensaje = {"role": "assistant", "content": respuesta}
    if pending_query:
        mensaje["pending_query"] = pending_query
    if pending_documents:
        mensaje["pending_documents"] = pending_documents
    agregar_mensaje(session_id, mensaje)

    return time.perf_counter() - inicio_guardado


# Registra las métricas de las respuestas que no necesitan consultar
# los documentos ni invocar el modelo de Ollama.
def registrar_respuesta_sin_rag(
    session_id: str,
    tiempo_guardado: float,
    tiempo_historial: float,
    tiempo_guardado_respuesta: float,
    tiempo_total: float,
    tipo_respuesta: str,
) -> None:
    print(
        "[CHAT] "
        f"Sesión: {session_id} | "
        f"Tipo: {tipo_respuesta} | "
        f"Guardado usuario: {tiempo_guardado:.2f}s | "
        f"Historial: {tiempo_historial:.2f}s | "
        f"Guardado respuesta: {tiempo_guardado_respuesta:.2f}s | "
        f"Total sin RAG: {tiempo_total:.2f}s"
    )


def responder_aclaracion(
    session_id: str,
    respuesta: str,
    pending_query: str | None,
    inicio_solicitud: float,
    tiempo_rag: float,
    pending_documents: list[str] | None = None,
    tipo_respuesta: str = "aclaración",
):
    tiempo_guardado = guardar_respuesta(
        session_id=session_id,
        respuesta=respuesta,
        pending_query=pending_query,
        pending_documents=pending_documents,
    )
    print(
        "[CHAT] "
        f"Sesión: {session_id} | Tipo: {tipo_respuesta} | "
        f"RAG: {tiempo_rag:.2f}s | "
        f"Guardado respuesta: {tiempo_guardado:.2f}s | "
        f"Total sin Ollama: {time.perf_counter() - inicio_solicitud:.2f}s"
    )
    return transmitir_mensaje(respuesta)


def consulta_sin_fuente(pregunta: str, fuentes: list[str]) -> str:
    """Conserva el trámite cuando el usuario decide consultar otra fuente."""
    for fuente in sorted(fuentes, key=len, reverse=True):
        pregunta = re.sub(re.escape(fuente), " ", pregunta, flags=re.IGNORECASE)
    return " ".join(pregunta.split())


# Coordina el historial, la detección de intenciones, el RAG,
# la construcción del contexto y la generación de respuestas.
#
# Devuelve un generador SSE que conserva los eventos token, done y error.
# La recuperación RAG se ejecuta antes de devolver el generador para que
# los errores de base de datos puedan propagarse antes de iniciar la
# transmisión HTTP.
def preparar_stream_chat(
    session_id: str,
    mensaje: str,
):
    inicio_solicitud = time.perf_counter()

    # Guarda primero el mensaje del usuario para conservar la persistencia.
    inicio_guardado = time.perf_counter()

    agregar_mensaje(
        session_id,
        {
            "role": "user",
            "content": mensaje,
        },
    )

    tiempo_guardado = time.perf_counter() - inicio_guardado

    # Recupera el historial de la conversación, incluido el mensaje actual.
    inicio_historial = time.perf_counter()

    historial = obtener_historial(session_id)

    tiempo_historial = time.perf_counter() - inicio_historial

    # Delega la clasificación del mensaje al servicio de intenciones.
    intencion = detectar_intencion(mensaje)

    # Obtiene una respuesta directa si se reconoció una intención social.
    respuesta_social = (
        obtener_respuesta_intencion(intencion) if intencion is not None else None
    )

    # Resuelve las intenciones sociales sin consultar el RAG ni Ollama.
    if respuesta_social is not None:
        tiempo_guardado_respuesta = guardar_respuesta(
            session_id=session_id,
            respuesta=respuesta_social,
        )

        tiempo_total = time.perf_counter() - inicio_solicitud

        registrar_respuesta_sin_rag(
            session_id=session_id,
            tiempo_guardado=tiempo_guardado,
            tiempo_historial=tiempo_historial,
            tiempo_guardado_respuesta=tiempo_guardado_respuesta,
            tiempo_total=tiempo_total,
            tipo_respuesta=f"intención: {intencion}",
        )

        return transmitir_mensaje(respuesta_social)

    # Recupera los fragmentos documentales más relevantes para la pregunta.
    inicio_rag = time.perf_counter()
    etiquetas = cargar_etiquetas()
    fuentes_etiquetadas = list(dict.fromkeys(etiquetas.values()))
    anterior = historial[-2] if len(historial) >= 2 else {}
    documentos_pendientes = anterior.get("pending_documents", [])
    documento_elegido = elegir_documento(
        mensaje, documentos_pendientes, fuentes_etiquetadas,
        permitir_variantes=True,
    )
    pendiente = (
        pregunta_pendiente(historial, mensaje)
        if not documentos_pendientes or documento_elegido else None
    )
    if documento_elegido:
        pregunta_busqueda = pendiente or mensaje
    elif pendiente:
        pregunta_busqueda = f"{pendiente} {mensaje}"
    else:
        pregunta_busqueda = mensaje
    if pendiente and modo_contrasena(f"{pendiente} {mensaje}") == "recuperar":
        pregunta_busqueda = re.sub(
            r"\b(?:cambiar|modificar|actualizar)\s+"
            r"(?:(?:la|mi|tu)\s+)?contraseña\b",
            "Recuperar contraseña",
            pendiente,
            count=1,
            flags=re.IGNORECASE,
        )
    elegidas = fuentes_mencionadas(mensaje, fuentes_etiquetadas)
    if not elegidas and pendiente:
        elegidas = fuentes_mencionadas(pendiente, fuentes_etiquetadas)
    opciones_busqueda = {"top_k": CANDIDATOS_RAG}
    if documento_elegido:
        opciones_busqueda["filenames"] = [documento_elegido]
    elif len(elegidas) == 1:
        nombres = [
            filename for filename, etiqueta in etiquetas.items()
            if normalizar(etiqueta) == normalizar(elegidas[0])
        ]
        opciones_busqueda["filenames"] = nombres

    resultados = recuperar_contexto(
        pregunta_busqueda,
        **opciones_busqueda,
    )

    tiempo_rag = time.perf_counter() - inicio_rag

    # Solo entrega al modelo los fragmentos dentro del umbral.
    resultados = [
        resultado
        for resultado in resultados
        if resultado["distance"] <= MAX_DISTANCE
    ]

    referencia = referencia_explicita(mensaje)
    if (
        not referencia
        and pendiente
        and not documento_elegido
        and len(normalizar(mensaje).split()) == 1
    ):
        pregunta_anterior = historial[-2].get("content", "")
        if "tipo de usuario" in pregunta_anterior or "plataforma o documento" in pregunta_anterior:
            referencia = mensaje.strip()
    if not referencia and pendiente and not documento_elegido:
        referencia = referencia_explicita(pendiente)

    if (
        referencia
        and not documento_elegido
        and referencia_es_fuente(mensaje, referencia, historial)
        and not fuentes_mencionadas(mensaje, fuentes_etiquetadas)
        and referencia_sin_evidencia(referencia, resultados, etiquetas)
    ):
        respuesta = aclaracion_fuente_no_disponible(referencia)
        return responder_aclaracion(
            session_id=session_id,
            respuesta=respuesta,
            pending_query=None,
            inicio_solicitud=inicio_solicitud,
            tiempo_rag=tiempo_rag,
        )

    if referencia and not fuentes_mencionadas(referencia, fuentes_etiquetadas):
        archivos = archivos_de_referencia(referencia, resultados, etiquetas)
        coincidentes = [
            resultado for resultado in resultados
            if resultado.get("filename") in archivos
        ]
        if coincidentes:
            resultados = coincidentes

    if not resultados:
        orientacion = orientacion_dato_faltante(mensaje, [], [])
        tiempo_guardado_respuesta = guardar_respuesta(
            session_id=session_id,
            respuesta=orientacion or MENSAJE_ORIENTACION,
        )

        tiempo_total = time.perf_counter() - inicio_solicitud

        print(
            "[CHAT] "
            f"Sesión: {session_id} | "
            "Tipo: sin contexto suficiente | "
            f"Guardado usuario: {tiempo_guardado:.2f}s | "
            f"Historial: {tiempo_historial:.2f}s | "
            f"RAG: {tiempo_rag:.2f}s | "
            f"Guardado respuesta: {tiempo_guardado_respuesta:.2f}s | "
            f"Total sin contexto: {tiempo_total:.2f}s"
        )

        return transmitir_mensaje(orientacion or MENSAJE_ORIENTACION)

    fuentes = fuentes_relacionadas(resultados, etiquetas)
    mencionadas = fuentes_mencionadas(mensaje, fuentes)
    documentos = {
        resultado.get("document_id") or resultado.get("filename")
        for resultado in resultados
    }

    if len(mencionadas) == 1:
        resultados = [
            resultado for resultado in resultados
            if normalizar(etiqueta_fuente(resultado, etiquetas) or "")
            == normalizar(mencionadas[0])
        ]
        documentos = {
            resultado.get("document_id") or resultado.get("filename")
            for resultado in resultados
        }
        if (
            pendiente
            and es_solicitud_breve(pendiente)
            and solo_indica_fuente(mensaje, mencionadas[0])
            and len(documentos) > 1
        ):
            respuesta = aclaracion_tipo_usuario(mencionadas[0])
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=f"{pendiente} en {mencionadas[0]}",
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
            )
    elif not mencionadas:
        cercanos = [
            resultado for resultado in resultados
            if resultado["distance"] - resultados[0]["distance"] <= MARGEN_FUENTES
        ]
        opciones = fuentes_relacionadas(cercanos, etiquetas)
        if len(opciones) > 1:
            respuesta = aclaracion_fuentes(opciones)
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=pendiente or mensaje,
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
            )
        if (
            len(opciones) == 1
            and not pendiente
            and es_solicitud_breve(mensaje)
            and len(documentos) > 1
        ):
            respuesta = aclaracion_tipo_usuario(opciones[0])
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=f"{mensaje} en {opciones[0]}",
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
            )

    if (
        not pendiente
        and not documento_elegido
        and es_pregunta_procedimental(mensaje)
    ):
        manuales = documentos_cercanos(resultados, MARGEN_DOCUMENTOS)
        fuentes_manuales = fuentes_relacionadas(
            [r for r in resultados if r.get("filename") in manuales], etiquetas
        )
        if len(manuales) > 1 and len(fuentes_manuales) == 1:
            manual_mencionado = elegir_documento(
                mensaje, manuales, fuentes_etiquetadas
            )
            if manual_mencionado:
                documento_elegido = manual_mencionado
                resultados = [
                    resultado for resultado in resultados
                    if resultado.get("filename") == manual_mencionado
                ]
            else:
                respuesta = aclaracion_documentos(fuentes_manuales[0], manuales[:4])
                return responder_aclaracion(
                    session_id=session_id,
                    respuesta=respuesta,
                    pending_query=mensaje,
                    pending_documents=manuales[:4],
                    inicio_solicitud=inicio_solicitud,
                    tiempo_rag=tiempo_rag,
                )

    orientacion = orientacion_dato_faltante(
        pregunta_busqueda,
        resultados,
        fuentes_relacionadas(resultados, etiquetas),
    )
    if orientacion:
        return responder_aclaracion(
            session_id=session_id,
            respuesta=orientacion,
            pending_query=None,
            inicio_solicitud=inicio_solicitud,
            tiempo_rag=tiempo_rag,
        )

    modo = modo_contrasena(pregunta_busqueda)
    if modo:
        if modo == "ambiguo" and evidencia_recuperacion(resultados):
            respuesta = aclaracion_modo_contrasena(fuentes[0] if len(fuentes) == 1 else None)
            consulta_pendiente = pregunta_busqueda
            if (
                referencia
                and archivos_de_referencia(referencia, resultados, etiquetas)
                and referencia_explicita(pregunta_busqueda) != referencia
            ):
                palabras = pregunta_busqueda.rsplit(" ", 1)
                if len(palabras) == 2 and normalizar(palabras[-1]) == normalizar(referencia):
                    consulta_pendiente = f"{palabras[0]} para {referencia}"
                else:
                    consulta_pendiente = f"{pregunta_busqueda} para {referencia}"
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=consulta_pendiente,
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
            )
        if modo in {"recuperar", "sesion"}:
            tema = "recuperar contraseña" if modo == "recuperar" else "cambiar contraseña"
            secciones = secciones_por_encabezado(resultados, tema)
            if modo == "sesion" and not secciones:
                respuesta = (
                    aclaracion_sesion_contrasena()
                    if evidencia_recuperacion(resultados)
                    else "Los fragmentos consultados no indican cómo cambiar "
                         "la contraseña desde una sesión iniciada. "
                         "¿Tienes otro documento sobre ese procedimiento?"
                )
                return responder_aclaracion(
                    session_id=session_id,
                    respuesta=respuesta,
                    pending_query=consulta_sin_fuente(
                        pregunta_busqueda, fuentes_etiquetadas
                    ),
                    inicio_solicitud=inicio_solicitud,
                    tiempo_rag=tiempo_rag,
                )
            archivos = list(dict.fromkeys(
                resultado.get("filename") for resultado, _ in secciones
                if resultado.get("filename")
            ))
            elegido = documento_elegido or elegir_documento(
                pregunta_busqueda, archivos, fuentes, permitir_variantes=True
            )
            if not elegido and len(archivos) == 1:
                elegido = archivos[0]
            if not elegido and len(archivos) > 1:
                respuesta = aclaracion_documentos(fuentes[0], archivos[:4])
                return responder_aclaracion(
                    session_id=session_id,
                    respuesta=respuesta,
                    pending_query=pregunta_busqueda,
                    pending_documents=archivos[:4],
                    inicio_solicitud=inicio_solicitud,
                    tiempo_rag=tiempo_rag,
                )
            if elegido:
                seccion = next(
                    (texto for resultado, texto in secciones
                     if resultado.get("filename") == elegido),
                    None,
                )
                if seccion:
                    nombre = Path(elegido).stem.replace("_", " ")
                    respuesta = f"Según «{nombre}», el documento indica:\n\n{seccion}"
                    return responder_aclaracion(
                        session_id=session_id,
                        respuesta=respuesta,
                        pending_query=None,
                        inicio_solicitud=inicio_solicitud,
                        tiempo_rag=tiempo_rag,
                        tipo_respuesta="extracto documental",
                    )
            respuesta = (
                "Los fragmentos consultados mencionan la recuperación de la "
                "contraseña, pero no muestran un procedimiento completo. "
                "¿Puedes indicar el manual o aportar el apartado con los pasos?"
                if modo == "recuperar"
                else aclaracion_sesion_contrasena()
            )
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=None,
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
            )

    if documento_elegido and es_pregunta_procedimental(pregunta_busqueda):
        respuesta = respuesta_seccion_documental(
            resultados, pregunta_busqueda, documento_elegido
        )
        if respuesta:
            return responder_aclaracion(
                session_id=session_id,
                respuesta=respuesta,
                pending_query=None,
                inicio_solicitud=inicio_solicitud,
                tiempo_rag=tiempo_rag,
                tipo_respuesta="extracto documental",
            )

    if es_pregunta_procedimental(pregunta_busqueda):
        resultados = seleccionar_contexto_procedimental(
            resultados, pregunta_busqueda
        )
    else:
        resultados = resultados[:TOP_K]

    # Construye el contexto con los fragmentos recuperados.
    inicio_contexto = time.perf_counter()

    contexto = construir_contexto(resultados)

    tiempo_construccion_contexto = time.perf_counter() - inicio_contexto

    # Prepara las instrucciones del modelo y el historial de conversación.
    messages = (
        [
            {
                "role": "system",
                "content": f"""
Eres un asistente de consulta documental.

Tu función es responder preguntas utilizando exclusivamente la información
de los documentos proporcionados a continuación.

REGLAS OBLIGATORIAS:

1. FUENTE DE INFORMACIÓN
   - Utiliza únicamente la información de los documentos proporcionados.
   - No utilices conocimientos externos.
   - No inventes, supongas ni completes información que no esté documentada.

2. INFORMACIÓN COMPLETA
   - Si la información disponible permite responder la pregunta,
     proporciona una respuesta clara, directa y precisa.
   - Conserva el significado de la información original.

3. INFORMACIÓN PARCIAL
   - Si la información disponible está relacionada con la pregunta, pero no
     permite responder todos sus aspectos, proporciona una respuesta parcial.
   - Incluye únicamente los datos que estén respaldados por los documentos.
   - Explica expresamente qué información solicitada no está especificada
     en los documentos.
   - No rechaces toda la respuesta cuando exista información útil y documentada.

4. INFORMACIÓN NO DOCUMENTADA
   - No afirmes ahorros económicos, reducción de costos, porcentajes, cifras,
     fechas, resultados, tecnologías, algoritmos, herramientas ni beneficios
     específicos si no aparecen expresamente en los documentos.
   - No conviertas una mejora operativa en una afirmación de ahorro económico.
   - No atribuyas funcionalidades o tecnologías que los documentos no mencionen.
   - Cuando falte un dato solicitado, indica que los documentos no lo especifican.

5. AUSENCIA DE INFORMACIÓN RELACIONADA
   - Si la información disponible no responde la pregunta, explica brevemente qué dato falta
     y pregunta por la plataforma, el trámite o el aspecto que necesita precisar.
   - No presentes un dato relacionado como si respondiera otra pregunta.
   - No inventes nombres de plataformas ni opciones ausentes de los documentos.
   - Si hay procedimientos distintos según el tipo de usuario y falta ese dato,
     pregunta cuál tipo de usuario es antes de dar pasos concretos.

6. REDACCIÓN
   - Responde siempre en español.
   - Utiliza un lenguaje claro, directo y conciso.
   - No agregues conclusiones, explicaciones o recomendaciones que no estén
     respaldadas por los documentos.
   - No menciones etiquetas internas ni cómo se preparó la información.
     Responde directamente; si necesitas atribuir un dato, di
     "según la información disponible".

Información de los documentos:

{contexto}
""",
            }
        ]
        + (
            [{"role": "user", "content": pregunta_busqueda}]
            if pendiente else [
                {"role": item["role"], "content": item.get("content", "")}
                for item in (historial if es_continuacion(mensaje) else historial[-1:])
            ]
        )
    )

    # Calcula las métricas del prompt. El contexto ya forma parte del
    # mensaje de sistema, por lo que no debe sumarse dos veces al total.
    contenido_sistema = messages[0]["content"]

    caracteres_historial = sum(len(item["content"]) for item in messages[1:])

    caracteres_sistema = len(contenido_sistema)
    caracteres_contexto = len(contexto)
    cantidad_mensajes_historial = len(messages) - 1

    caracteres_totales = caracteres_sistema + caracteres_historial

    print(
        "[PROMPT] "
        f"Sesión: {session_id} | "
        f"Mensajes historial: {cantidad_mensajes_historial} | "
        f"Caracteres sistema: {caracteres_sistema} | "
        f"Caracteres contexto: {caracteres_contexto} | "
        f"Caracteres historial: {caracteres_historial} | "
        f"Caracteres totales aproximados: {caracteres_totales}"
    )

    # Mide el tiempo transcurrido antes de comenzar la generación.
    tiempo_previo_ollama = time.perf_counter() - inicio_solicitud

    # Transmite progresivamente la respuesta del modelo y guarda el
    # mensaje completo al finalizar correctamente la generación.
    def transmitir_respuesta():
        respuesta_completa = ""
        buffer_inicial = ""
        reemplazar_respuesta_plana = False

        inicio_generacion = time.perf_counter()
        tiempo_primer_fragmento = None
        generacion_exitosa = False

        try:
            # Cada fragmento se envía al cliente y se acumula para guardarlo.
            for contenido in generar_respuesta_ollama(messages):
                if not contenido:
                    continue

                # Registra cuánto tarda Ollama en entregar el primer fragmento.
                if tiempo_primer_fragmento is None:
                    tiempo_primer_fragmento = time.perf_counter() - inicio_generacion

                respuesta_completa += contenido
                if reemplazar_respuesta_plana:
                    continue
                buffer_inicial += contenido
                if buffer_inicial.startswith(MENSAJE_ANTERIOR_SIN_CONTEXTO):
                    reemplazar_respuesta_plana = True
                    buffer_inicial = ""
                    continue
                if MENSAJE_ANTERIOR_SIN_CONTEXTO.startswith(buffer_inicial):
                    continue
                yield crear_evento_sse("token", {"content": buffer_inicial})
                buffer_inicial = ""

            generacion_exitosa = True
            if reemplazar_respuesta_plana:
                respuesta_completa = MENSAJE_ORIENTACION
                yield crear_evento_sse("token", {"content": respuesta_completa})
            elif buffer_inicial:
                yield crear_evento_sse("token", {"content": buffer_inicial})

        except OllamaServiceError as e:
            # Informa del error de generación sin guardar una respuesta parcial.
            print(f"Error durante la generación con Ollama: {e}")

            yield crear_evento_sse(
                "error",
                {
                    "code": "GENERATION_FAILED",
                    "message": "No fue posible completar la respuesta.",
                },
            )

            return

        finally:
            # Registra las métricas incluso cuando la generación falla.
            tiempo_generacion = time.perf_counter() - inicio_generacion

            if tiempo_primer_fragmento is not None:
                primer_fragmento = f"{tiempo_primer_fragmento:.2f}s"
            else:
                primer_fragmento = "N/D"

            print(
                "[CHAT] "
                f"Sesión: {session_id} | "
                f"Guardado usuario: {tiempo_guardado:.2f}s | "
                f"Historial: {tiempo_historial:.2f}s | "
                f"RAG: {tiempo_rag:.2f}s | "
                f"Construcción contexto: "
                f"{tiempo_construccion_contexto:.2f}s | "
                f"Previo a Ollama: {tiempo_previo_ollama:.2f}s | "
                f"Primer fragmento Ollama: {primer_fragmento}"
            )

            print(
                "[CHAT] "
                f"Sesión: {session_id} | "
                f"Generación total: {tiempo_generacion:.2f}s | "
                f"Caracteres: {len(respuesta_completa)} | "
                f"Generación exitosa: {generacion_exitosa}"
            )

        # Persiste la respuesta completa solo si se recibió contenido.
        if respuesta_completa:
            try:
                tiempo_guardado_respuesta = guardar_respuesta(
                    session_id=session_id,
                    respuesta=respuesta_completa,
                )

                print(
                    "[CHAT] "
                    f"Sesión: {session_id} | "
                    f"Guardado respuesta: "
                    f"{tiempo_guardado_respuesta:.2f}s"
                )

            except Exception as e:
                # Informa si la respuesta se generó, pero no pudo guardarse.
                print(f"Error al guardar la respuesta: {e}")

                yield crear_evento_sse(
                    "error",
                    {
                        "code": "HISTORY_SAVE_FAILED",
                        "message": (
                            "La respuesta se generó, pero no pudo "
                            "guardarse en el historial."
                        ),
                    },
                )

                return

        # Notifica al cliente que terminó el procesamiento del flujo.
        yield crear_evento_sse(
            "done",
            {"message": "Respuesta completada"},
        )

    return transmitir_respuesta()
