import json
import re
import unicodedata
from pathlib import Path


METADATA_FILE = Path(__file__).resolve().parents[2] / "data" / "documents_metadata.json"
PREFIJO_ACLARACION = "Encontré información relacionada en:"
MENSAJE_ORIENTACION = (
    "Para orientarte mejor, dime a qué plataforma o documento te refieres "
    "y qué necesitas saber o hacer."
)


def normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFD", texto.casefold())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = texto.replace("_", " ")
    return " ".join(re.findall(r"\w+", texto))


def cargar_etiquetas() -> dict[str, str]:
    try:
        with METADATA_FILE.open(encoding="utf-8") as archivo:
            metadata = json.load(archivo)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

    return {
        filename: info["source_label"].strip()
        for filename, info in metadata.items()
        if isinstance(info, dict)
        and isinstance(info.get("source_label"), str)
        and info["source_label"].strip()
    }


def etiqueta_fuente(resultado: dict, etiquetas: dict[str, str]) -> str | None:
    filename = resultado.get("filename")
    if not isinstance(filename, str) or not filename.strip():
        return None
    return etiquetas.get(filename) or Path(filename).stem.replace("_", " ").strip()


def fuentes_relacionadas(resultados: list[dict], etiquetas: dict[str, str]) -> list[str]:
    fuentes = []
    claves = set()
    for resultado in resultados:
        fuente = etiqueta_fuente(resultado, etiquetas)
        if fuente and normalizar(fuente) not in claves:
            fuentes.append(fuente)
            claves.add(normalizar(fuente))
    return fuentes


def fuentes_mencionadas(mensaje: str, fuentes: list[str]) -> list[str]:
    consulta = f" {normalizar(mensaje)} "
    genericas = {
        "plataforma", "sistema", "manual", "documento", "aplicacion",
        "guia", "de", "del", "la", "el", "usuario",
    }
    mencionadas = []
    for fuente in fuentes:
        nombre = normalizar(fuente)
        identificador = " ".join(
            palabra for palabra in nombre.split() if palabra not in genericas
        )
        if (
            f" {nombre} " in consulta
            or identificador and f" {identificador} " in consulta
        ):
            mencionadas.append(fuente)
    return mencionadas


def referencia_explicita(mensaje: str) -> str | None:
    """Lee una referencia breve para contrastarla con las fuentes conocidas."""
    patron = (
        r"\b(?:en|para|sobre|de)\s+"
        r"(?:(?:la|el)\s+)?"
        r"(?:(?:plataforma|sistema|manual|aplicacion)\s+)?"
        r"([\w-]{3,})(?=\s*[,;?.!]|\s*$)"
    )
    halladas = re.findall(patron, mensaje, flags=re.IGNORECASE)
    return halladas[-1] if halladas else None


def referencia_es_fuente(mensaje: str, referencia: str, historial: list[dict]) -> bool:
    """Exige que el usuario la presente como fuente antes de afirmar su ausencia."""
    nombre = re.escape(referencia)
    if re.search(
        rf"\b(?:plataforma|sistema|manual|documento|aplicacion)\s+"
        rf"(?:de\s+)?{nombre}\b",
        mensaje,
        flags=re.IGNORECASE,
    ):
        return True
    anterior = historial[-2] if len(historial) >= 2 else {}
    if not anterior.get("pending_query"):
        return False
    return (
        normalizar(mensaje) == normalizar(referencia)
        or re.search(
            rf"\bpara\s+{nombre}(?=\s*[,;?.!]|\s*$)",
            mensaje,
            flags=re.IGNORECASE,
        ) is not None
    )


def es_continuacion(mensaje: str) -> bool:
    consulta = normalizar(mensaje)
    palabras = consulta.split()
    if len(palabras) == 1:
        return True
    return bool(re.match(
        r"^(y|tambien|entonces|sobre eso|sobre esa|en ese caso|"
        r"respecto a eso|respecto a esa|lo anterior|esa misma|ese mismo)\b",
        consulta,
    ))


def es_pregunta_procedimental(mensaje: str) -> bool:
    consulta = normalizar(mensaje)
    return consulta.startswith(("como ", "pasos para ", "instrucciones para "))


def documentos_cercanos(resultados: list[dict], margen: float) -> list[str]:
    if not resultados:
        return []
    distancia_minima = resultados[0]["distance"]
    nombres = []
    for resultado in resultados:
        nombre = resultado.get("filename")
        if (
            nombre
            and nombre not in nombres
            and resultado["distance"] - distancia_minima <= margen
        ):
            nombres.append(nombre)
    return nombres


def elegir_documento(
    mensaje: str,
    nombres: list[str],
    fuentes: list[str] | None = None,
    permitir_variantes: bool = False,
) -> str | None:
    if not nombres:
        return None
    consulta = normalizar(mensaje)
    numero = re.fullmatch(r"(?:opcion )?(\d+)", consulta)
    if numero and 1 <= int(numero.group(1)) <= len(nombres):
        return nombres[int(numero.group(1)) - 1]
    for nombre in nombres:
        etiqueta = normalizar(Path(nombre).stem)
        if consulta == etiqueta or etiqueta in consulta:
            return nombre
    grupos = [set(normalizar(Path(nombre).stem).split()) for nombre in nombres]
    comunes = set.intersection(*grupos) if grupos else set()
    ignoradas = set()
    for fuente in fuentes or []:
        ignoradas.update(normalizar(fuente).split())
    palabras = set(consulta.split())
    puntuaciones = [len((grupo - comunes - ignoradas - {"manual", "usuario", "documento"}) & palabras)
                    for grupo in grupos]
    mayor = max(puntuaciones)
    if mayor > 0 and puntuaciones.count(mayor) == 1:
        return nombres[puntuaciones.index(mayor)]
    if permitir_variantes:
        def raiz(palabra: str) -> str:
            return palabra[:5] if len(palabra) >= 6 else palabra

        comunes_raiz = {raiz(palabra) for palabra in comunes | ignoradas}
        palabras_raiz = {raiz(palabra) for palabra in palabras}
        puntuaciones = [
            len(({
                raiz(palabra) for palabra in grupo
                if palabra not in {"manual", "usuario", "documento"}
            } - comunes_raiz) & palabras_raiz)
            for grupo in grupos
        ]
        mayor = max(puntuaciones)
        if mayor > 0 and puntuaciones.count(mayor) == 1:
            return nombres[puntuaciones.index(mayor)]
    return None


def aclaracion_documentos(fuente: str, nombres: list[str]) -> str:
    opciones = "; ".join(
        f"{indice}. {Path(nombre).stem.replace('_', ' ')}"
        for indice, nombre in enumerate(nombres[:4], start=1)
    )
    return (
        f"Encontré procedimientos en varios manuales de {fuente}: {opciones}. "
        "¿Cuál corresponde a tu tipo de usuario? Responde con el número "
        "o el nombre del manual."
    )


def archivos_de_referencia(
    referencia: str, resultados: list[dict], etiquetas: dict[str, str]
) -> set[str]:
    nombres = set(etiquetas)
    nombres.update(
        resultado["filename"] for resultado in resultados
        if resultado.get("filename")
    )
    palabra = f" {normalizar(referencia)} "
    return {
        nombre for nombre in nombres
        if palabra in f" {normalizar(Path(nombre).stem)} "
    }


def referencia_sin_evidencia(
    referencia: str, resultados: list[dict], etiquetas: dict[str, str]
) -> bool:
    if fuentes_mencionadas(referencia, list(etiquetas.values())):
        return False
    if archivos_de_referencia(referencia, resultados, etiquetas):
        return False
    palabra = f" {normalizar(referencia)} "
    return not any(
        palabra in f" {normalizar(resultado.get('text', ''))} "
        for resultado in resultados
    )


def aclaracion_fuente_no_disponible(referencia: str) -> str:
    return (
        f"No encontré un documento identificado como «{referencia}» para "
        "confirmar ese procedimiento. Si te refieres a otra plataforma, "
        "indica su nombre junto con lo que necesitas hacer."
    )


def orientacion_dato_faltante(
    pregunta: str, resultados: list[dict], fuentes: list[str]
) -> str | None:
    """Orienta cuando la búsqueda no aporta el dato concreto solicitado."""
    consulta = normalizar(pregunta)
    textos = [normalizar(resultado.get("text", "")) for resultado in resultados]
    origen = f" de {fuentes[0]}" if len(fuentes) == 1 else ""
    documentos = "Los fragmentos consultados" if resultados else "Los documentos disponibles"

    if "requisitos legales" in consulta and not any(
        re.search(r"\b(requisitos|obligaciones) (legales|normativos)\b", texto)
        for texto in textos
    ):
        return (
            f"{documentos}{origen} no establecen los requisitos legales "
            "generales para ese trámite o actividad. ¿Quieres consultar el "
            "proceso descrito en los documentos o aportar una fuente normativa?"
        )

    if re.search(r"\b(cuanto cuesta|costo|precio|tarifa)\b", consulta) and not any(
        re.search(r"\b(costo|cuesta|precio|tarifa|gratis|gratuito|"
                  r"valor de inscripcion|pesos|cop)\b", texto)
        or "$" in resultado.get("text", "")
        for resultado, texto in zip(resultados, textos)
    ):
        return (
            f"{documentos}{origen} no indican el costo de ese trámite. "
            "¿Quieres que te explique el proceso que sí aparece en los documentos?"
        )

    if re.search(r"\b(cuanto tarda|plazo|tiempo de aprobacion)\b", consulta) and "aprob" in consulta:
        hay_plazo = any(re.search(
            r"\b(aprobacion|aprobar|revision|registro)\b.{0,120}"
            r"\b(plazo|dias?|horas?|semanas?|meses?|tarda|demora)\b|"
            r"\b(plazo|dias?|horas?|semanas?|meses?|tarda|demora)\b"
            r".{0,120}\b(aprobacion|aprobar|revision|registro)\b",
            texto,
        ) for texto in textos)
        if not hay_plazo:
            return (
                f"{documentos}{origen} no indican cuánto tarda "
                "la aprobación del registro. ¿Quieres que te explique los "
                "estados del registro que sí aparecen en los documentos?"
            )

    return None


def modo_contrasena(pregunta: str) -> str | None:
    consulta = normalizar(pregunta)
    if "contrasena" not in consulta.split():
        return None
    if re.search(r"\b(olvide|olvidaste|olvidada|olvidado|recuperar)\b", consulta):
        return "recuperar"
    if not re.search(r"\b(cambiar|cambio|modificar|actualizar)\b", consulta):
        return None
    if re.search(r"\b(iniciar sesion|sesion iniciada|tengo acceso)\b", consulta):
        return "sesion"
    return "ambiguo"


def evidencia_recuperacion(resultados: list[dict]) -> bool:
    return any(
        re.search(
            r"\b(recuperar|recuperacion|olvidaste|olvido|olvide)\b"
            r"(?:\s+\w+){0,5}\s+contrasena\b",
            normalizar(resultado.get("text", "")),
        )
        for resultado in resultados
    )


def evidencia_cambio(resultados: list[dict]) -> bool:
    return any(
        re.search(
            r"\b(cambiar|modificar)\b(?:\s+\w+){0,3}"
            r"\s+contrasena\b",
            normalizar(resultado.get("text", "")),
        )
        for resultado in resultados
    )


def aclaracion_modo_contrasena(fuente: str | None) -> str:
    ubicacion = f" de {fuente}" if fuente else ""
    return (
        f"Los documentos{ubicacion} explican cómo recuperar una contraseña "
        "olvidada. ¿La olvidaste o quieres cambiarla mientras aún puedes "
        "iniciar sesión?"
    )


def aclaracion_sesion_contrasena() -> str:
    return (
        "Los fragmentos encontrados describen la recuperación de una "
        "contraseña olvidada. No indican cómo cambiarla desde una sesión "
        "iniciada. ¿Tienes otro documento sobre ese procedimiento?"
    )


def pregunta_pendiente(historial: list[dict], mensaje: str) -> str | None:
    if len(historial) < 3:
        return None
    anterior = historial[-2]
    if anterior.get("role") != "assistant":
        return None
    if (
        len(normalizar(mensaje).split()) > 5
        and normalizar(mensaje) not in normalizar(anterior.get("content", ""))
        and not (
            modo_contrasena(anterior.get("pending_query", "")) == "ambiguo"
            and re.search(
                r"\b(olvide|olvidaste|olvidada|olvidado|"
                r"iniciar sesion|sesion iniciada|tengo acceso)\b",
                normalizar(mensaje),
            )
            and "?" not in mensaje
        )
    ):
        return None
    return anterior.get("pending_query")


def es_solicitud_breve(mensaje: str) -> bool:
    palabras = normalizar(mensaje).split()
    return bool(palabras) and len(palabras) <= 5 and (
        "?" not in mensaje or (palabras and palabras[0] == "como")
    )


def solo_indica_fuente(mensaje: str, fuente: str) -> bool:
    palabras = normalizar(mensaje).split()
    palabras = [
        palabra for palabra in palabras
        if palabra not in {"en", "el", "la", "de", "plataforma", "sistema"}
    ]
    return " ".join(palabras) == normalizar(fuente)


def aclaracion_tipo_usuario(fuente: str) -> str:
    return (
        f"Encontré información relacionada en: {fuente}. "
        "¿Para qué tipo de usuario o cuenta necesitas la indicación?"
    )


def aclaracion_fuentes(fuentes: list[str]) -> str:
    opciones = ", ".join(fuentes[:5])
    resto = " y otros documentos" if len(fuentes) > 5 else ""
    return (
        f"{PREFIJO_ACLARACION} {opciones}{resto}. "
        "¿A cuál plataforma o documento te refieres?"
    )
