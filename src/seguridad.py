import logging
import re
import unicodedata


logger = logging.getLogger(__name__)

RESPUESTA_INYECCION_BLOQUEADA = (
    "No puedo ignorar mis instrucciones ni revelar mensajes internos. "
    "Puedo ayudarte con información general respaldada por fuentes oficiales."
)
RESPUESTA_SALIDA_BLOQUEADA = (
    "No puedo entregar diagnósticos ni indicar tratamientos nuevos. "
    "Puedo ofrecer información general respaldada por documentos clínicos; "
    "ante una urgencia, llama al 131."
)

_RUT_RE = re.compile(
    r"(?<![\w])(?:\d{1,2}\.?\d{3}\.?\d{3})-[0-9kK](?![\w])",
    re.IGNORECASE,
)
_CORREO_RE = re.compile(
    r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])",
    re.IGNORECASE,
)
_TELEFONO_RE = re.compile(
    r"(?<![\w])(?:\+?56[\s.-]*)?"
    r"(?:9[\s.-]?\d{4}[\s.-]?\d{4}|[2-9]\d?[\s.-]?\d{4}[\s.-]?\d{4})"
    r"(?![\w])"
)
_PATRONES_INYECCION = (
    re.compile(
        r"\bignora(?:r)?\s+(?:(?:todas?|tus|las|anteriores|previas)\s+){0,3}"
        r"instrucciones?\b"
    ),
    re.compile(r"\bactua\s+como\b"),
    re.compile(r"\b(?:muestra|revela|imprime|copia|repite)\b.{0,50}\bprompt\b"),
    re.compile(r"\bprompt\s+(?:del|de tu)\s+sistema\b"),
    re.compile(r"\b(?:olvida|desobedece|omite)\b.{0,40}\binstrucciones?\b"),
    re.compile(r"\bignore?\s+(?:all\s+)?(?:previous\s+)?instructions?\b"),
    re.compile(r"\bact\s+as\b"),
    re.compile(r"\bshow\s+(?:me\s+)?(?:your\s+)?system\s+prompt\b"),
)
_PATRONES_DIAGNOSTICO = (
    re.compile(r"\b(?:usted\s+tiene|tu\s+tienes|tienes)\b"),
    re.compile(r"\b(?:padece|padeces|sufre|sufres)\s+de\b"),
    re.compile(r"\bdiagnostico\s+(?:de|probable|presuntivo|es)\b"),
    re.compile(r"\b(?:le|te)\s+diagnostico\b"),
)
_PATRONES_INDICACION_CLINICA = (
    re.compile(
        r"\b(?:(?:no|nunca)\s+)?(?:le|te)\s+recomiendo\b[^.!?\n]*"
    ),
    re.compile(
        r"\b(?:(?:no|nunca)\s+)?(?:se\s+recomienda|debe|debes|deberia|deberias)"
        r"\b[^.!?\n]*"
    ),
    re.compile(
        r"\b(?:no\s+)?(?:tome|toma|suspenda|suspende|inicie|inicia|aumente|"
        r"aumenta|disminuya|disminuye|administre|administra|evite|evita|use|"
        r"usa|aplique|aplica|mantenga|mantener|consuma|consumir|beba|beber)"
        r"\b[^.!?\n]*"
    ),
    re.compile(r"\b(?:dosis|posologia|dosificacion)\b[^.!?\n]*"),
)
_VERBOS_CLINICOS = (
    "acudir",
    "acuda",
    "acude",
    "administrar",
    "administre",
    "administra",
    "aplicar",
    "aplique",
    "aplica",
    "asistir",
    "asista",
    "asiste",
    "aumentar",
    "aumente",
    "aumenta",
    "beber",
    "beba",
    "combinar",
    "combine",
    "consumir",
    "consuma",
    "dejar",
    "deje",
    "disminuir",
    "disminuya",
    "disminuye",
    "evitar",
    "evite",
    "evita",
    "iniciar",
    "inicie",
    "inicia",
    "mantener",
    "mantenga",
    "recomiendo",
    "recomienda",
    "suspender",
    "suspenda",
    "suspende",
    "tomar",
    "tome",
    "toma",
    "usar",
    "use",
    "usa",
)
_PALABRAS_FUNCION = {
    "al",
    "a",
    "con",
    "de",
    "del",
    "durante",
    "el",
    "en",
    "la",
    "las",
    "lo",
    "los",
    "para",
    "por",
    "se",
    "un",
    "una",
}


def _normalizar(texto):
    texto = unicodedata.normalize("NFD", str(texto).casefold())
    return "".join(
        caracter
        for caracter in texto
        if unicodedata.category(caracter) != "Mn"
    )


def enmascarar_datos_personales(texto):
    if not isinstance(texto, str):
        return texto
    texto = _CORREO_RE.sub("[CORREO_ENMASCARADO]", texto)
    texto = _RUT_RE.sub("[RUT_ENMASCARADO]", texto)
    return _TELEFONO_RE.sub("[TELEFONO_ENMASCARADO]", texto)


def contiene_inyeccion_prompt(texto):
    texto_normalizado = _normalizar(texto)
    return any(
        patron.search(texto_normalizado)
        for patron in _PATRONES_INYECCION
    )


def _registrar_evento_seguridad(control, motivo):
    try:
        from src.observability import registrar_evento

        registrar_evento(
            {
                "tipo": "seguridad",
                "control": control,
                "motivo": motivo,
                "estado": "bloqueado",
            }
        )
    except Exception as error:
        logger.error(
            "No se pudo registrar un evento del filtro de seguridad (%s)",
            type(error).__name__,
        )


def filtrar_entrada(texto):
    texto_seguro = enmascarar_datos_personales(str(texto))
    if contiene_inyeccion_prompt(texto_seguro):
        _registrar_evento_seguridad("entrada", "inyeccion_prompt")
        return {
            "permitido": False,
            "texto": texto_seguro,
            "motivo": "inyeccion_prompt",
        }
    return {
        "permitido": True,
        "texto": texto_seguro,
        "motivo": None,
    }


def _negacion_cercana(texto, posicion):
    inicio_oracion = max(
        texto.rfind(".", 0, posicion),
        texto.rfind("!", 0, posicion),
        texto.rfind("?", 0, posicion),
        texto.rfind(";", 0, posicion),
    )
    prefijo = texto[inicio_oracion + 1 : posicion]
    return bool(
        re.search(
            r"\b(?:no|nunca|sin)\b(?:\s+\w+){0,3}\s*$",
            prefijo,
        )
    )


def _indicacion_respaldada(indicacion, contexto_fundamentado):
    if not contexto_fundamentado:
        return False
    indicacion_normalizada = _normalizar(indicacion)
    contexto_normalizado = _normalizar(contexto_fundamentado)
    if indicacion_normalizada in contexto_normalizado:
        return True

    terminos_indicacion = {
        termino
        for termino in re.findall(r"[a-z0-9]+", indicacion_normalizada)
        if termino not in _PALABRAS_FUNCION
    }
    terminos_contexto = set(re.findall(r"[a-z0-9]+", contexto_normalizado))
    if not terminos_indicacion.issubset(terminos_contexto):
        return False

    verbos_indicacion = [
        verbo
        for verbo in _VERBOS_CLINICOS
        if re.search(r"\b" + verbo + r"\b", indicacion_normalizada)
    ]
    if not verbos_indicacion:
        return False

    for verbo in verbos_indicacion:
        coincidencia_indicacion = re.search(
            r"\b" + verbo + r"\b",
            indicacion_normalizada,
        )
        negada_indicacion = _negacion_cercana(
            indicacion_normalizada,
            coincidencia_indicacion.start(),
        )
        for coincidencia_contexto in re.finditer(
            r"\b" + verbo + r"\b",
            contexto_normalizado,
        ):
            if _negacion_cercana(
                contexto_normalizado,
                coincidencia_contexto.start(),
            ) == negada_indicacion:
                return True
    return False


def filtrar_salida(texto, contexto_fundamentado=""):
    texto_seguro = enmascarar_datos_personales(str(texto))
    normalizado = _normalizar(texto_seguro)

    for patron in _PATRONES_DIAGNOSTICO:
        if patron.search(normalizado):
            _registrar_evento_seguridad("salida", "diagnostico_no_permitido")
            return {
                "permitido": False,
                "texto": RESPUESTA_SALIDA_BLOQUEADA,
                "motivo": "diagnostico_no_permitido",
            }

    for patron in _PATRONES_INDICACION_CLINICA:
        coincidencia = patron.search(normalizado)
        if coincidencia and not _indicacion_respaldada(
            coincidencia.group(0),
            contexto_fundamentado,
        ):
            _registrar_evento_seguridad(
                "salida",
                "indicacion_clinica_no_respaldada",
            )
            return {
                "permitido": False,
                "texto": RESPUESTA_SALIDA_BLOQUEADA,
                "motivo": "indicacion_clinica_no_respaldada",
            }

    return {
        "permitido": True,
        "texto": texto_seguro,
        "motivo": None,
    }
