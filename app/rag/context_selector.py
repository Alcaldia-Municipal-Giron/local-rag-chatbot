import re
import unicodedata
from pathlib import Path


ENCABEZADO = re.compile(r"^\d+(?:\.\d+){0,3}\.?\s+(.{3,100})$")
INICIOS_DE_PASO = {
    "abre", "accede", "completa", "complete", "envia", "envía", "envie",
    "envíe", "escribe", "haga", "haz",
    "guarda", "guardar", "ingresa", "ingrese", "introduce", "introduzca",
    "pulsa", "pulse", "recibe", "recibir", "selecciona", "seleccione",
    "sube", "verifica", "verificar",
}
PALABRAS_VACIAS = {
    "a", "al", "como", "con", "cual", "de", "del", "el", "en", "es",
    "la", "las", "lo", "los", "para", "por", "que", "se", "un", "una",
    "y",
}


def terminos(texto: str) -> set[str]:
    texto = unicodedata.normalize("NFD", texto.casefold())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    palabras = re.findall(r"\w+", texto)
    return {
        palabra[:5] if len(palabra) >= 6 else palabra
        for palabra in palabras
        if palabra not in PALABRAS_VACIAS and len(palabra) >= 4
    }


def es_encabezado(linea: str) -> bool:
    linea = linea.strip()
    coincidencia = ENCABEZADO.fullmatch(linea)
    if not coincidencia or linea.endswith("."):
        return False
    primer_termino = coincidencia.group(1).split()[0].casefold()
    return primer_termino not in INICIOS_DE_PASO


def recortar_seccion(
    texto: str, pregunta: str, incluir_relacionadas: bool = False
) -> str:
    """Aísla una sección numerada claramente relacionada con la pregunta."""
    lineas = texto.splitlines()
    indices = [
        indice for indice, linea in enumerate(lineas)
        if es_encabezado(linea)
    ]
    if not indices:
        return texto

    inicios = [0] + indices if indices[0] > 0 else indices
    opciones = []
    consulta = terminos(pregunta)
    for posicion, inicio in enumerate(inicios):
        fin = inicios[posicion + 1] if posicion + 1 < len(inicios) else len(lineas)
        segmento = lineas[inicio:fin]
        encabezado = segmento[0] if inicio in indices else ""
        cuerpo = "\n".join(segmento[1:] if encabezado else segmento)
        puntuacion = 3 * len(consulta & terminos(encabezado))
        puntuacion += len(consulta & terminos(cuerpo))
        opciones.append((puntuacion, "\n".join(segmento).strip()))

    ordenadas = sorted(opciones, key=lambda item: item[0], reverse=True)
    if ordenadas[0][0] < 4:
        return texto
    if len(ordenadas) > 1 and ordenadas[0][0] - ordenadas[1][0] < 2:
        return texto
    if incluir_relacionadas:
        minimo = max(4, (2 * ordenadas[0][0] + 2) // 3)
        relacionadas = [
            segmento for puntuacion, segmento in opciones
            if puntuacion >= minimo
        ]
        if (
            indices[0] > 0
            and len(opciones) > 1
            and opciones[0][0] >= 2
            and len(opciones[0][1]) <= 900
            and opciones[1][1] in relacionadas
        ):
            relacionadas.insert(0, opciones[0][1])
        if len(relacionadas) > 1:
            return "\n\n".join(relacionadas)
    return ordenadas[0][1]


def seleccionar_contexto_procedimental(
    resultados: list[dict], pregunta: str, limite: int = 2
) -> list[dict]:
    seleccionados = []
    for resultado in resultados[:limite]:
        seleccionado = resultado.copy()
        seleccionado["text"] = recortar_seccion(resultado["text"], pregunta)
        seleccionados.append(seleccionado)
    return seleccionados


def respuesta_seccion_documental(
    resultados: list[dict], pregunta: str, filename: str
) -> str | None:
    """Devuelve una sección completa del manual elegido sin generar pasos nuevos."""
    for resultado in resultados:
        if resultado.get("filename") != filename:
            continue
        recortado = recortar_seccion(
            resultado.get("text", ""), pregunta, incluir_relacionadas=True
        )
        if recortado == resultado.get("text", "") or len(recortado.split()) < 12:
            continue
        lineas = [linea.strip() for linea in recortado.splitlines() if linea.strip()]
        if len(lineas) < 2 or not any(es_encabezado(linea) for linea in lineas):
            continue
        nombre = Path(filename).stem.replace("_", " ")
        cuerpo = "\n\n".join(lineas)
        respuesta = f"Según «{nombre}», el manual indica:\n\n{cuerpo}"
        if "regis" in terminos(pregunta) and "enviar registro" not in recortado.casefold():
            respuesta += "\n\nEstas secciones no especifican el paso final de envío."
        return respuesta
    return None


def secciones_por_encabezado(
    resultados: list[dict], tema: str
) -> list[tuple[dict, str]]:
    """Busca secciones cuyo título cubre el tema, sin generar instrucciones."""
    buscados = terminos(tema)
    coincidencias = []
    for resultado in resultados:
        lineas = resultado.get("text", "").splitlines()
        indices = [
            indice for indice, linea in enumerate(lineas)
            if es_encabezado(linea) or es_encabezado_simple(linea)
        ]
        for posicion, inicio in enumerate(indices):
            titulo = lineas[inicio].strip()
            if not buscados.issubset(terminos(titulo)):
                continue
            fin = indices[posicion + 1] if posicion + 1 < len(indices) else len(lineas)
            seccion = "\n".join(linea.strip() for linea in lineas[inicio:fin]).strip()
            if len(seccion.split()) >= 15:
                coincidencias.append((resultado, seccion))
    return coincidencias


def es_encabezado_simple(linea: str) -> bool:
    """Reconoce títulos sin numeración conservando un corte prudente."""
    linea = linea.strip()
    if linea.startswith("#"):
        return bool(linea.lstrip("# "))
    if re.match(r"^\d+(?:\.\d+){0,3}\.?\s+|^paso\s+\d+\b", linea, re.IGNORECASE):
        return False
    palabras = linea.split()
    return (
        2 <= len(palabras) <= 9
        and len(linea) <= 90
        and not linea.endswith((".", ":", ";", ",", "?", "!"))
        and "|" not in linea
        and palabras[0].casefold() not in INICIOS_DE_PASO
    )
