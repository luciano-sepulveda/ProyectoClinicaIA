import contextvars
import hashlib
import json
import logging
import math
import os
import time
import tracemalloc
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps

from src.seguridad import enmascarar_datos_personales

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(ROOT_DIR, "data", "observabilidad")
LOG_FILE = os.path.join(LOG_DIR, "ejecuciones.jsonl")

logger = logging.getLogger(__name__)

_TRACE_ID = contextvars.ContextVar("clinica_trace_id", default=None)
_TRACE_STATE = contextvars.ContextVar("clinica_trace_state", default=None)
_LANGSMITH_CLIENT = None
_LANGSMITH_WARNING_EMITIDO = False

_CAMPOS_PRIVADOS = {
    "consulta",
    "consulta_busqueda",
    "query",
    "prompt",
    "paciente",
    "patient",
    "patient_name",
    "nombre_paciente",
    "respuesta",
    "response",
    "contenido",
    "content",
    "texto",
    "text",
    "historial",
    "antecedentes",
    "messages",
    "input",
    "inputs",
    "output",
    "outputs",
    "arguments",
    "args",
}

_NODOS_AGENTE = (
    "_nodo_guardia_urgencia",
    "_nodo_filtrar_entrada",
    "_nodo_planificar",
    "_nodo_reservar",
    "_nodo_consultar_rag",
    "_nodo_derivar_humano",
    "_nodo_responder",
    "_nodo_guardar_memoria",
)


def _campo_privado(nombre):
    return str(nombre).strip().lower() in _CAMPOS_PRIVADOS


def _filtrar_campos_privados(valor):
    if isinstance(valor, dict):
        return {
            clave: _filtrar_campos_privados(item)
            for clave, item in valor.items()
            if not _campo_privado(clave)
        }
    if isinstance(valor, list):
        return [_filtrar_campos_privados(item) for item in valor]
    if isinstance(valor, tuple):
        return [_filtrar_campos_privados(item) for item in valor]
    if isinstance(valor, str):
        return enmascarar_datos_personales(valor)
    return valor


def registrar_evento(evento):
    os.makedirs(LOG_DIR, exist_ok=True)
    registro = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **_filtrar_campos_privados(evento),
    }
    trace_id = _TRACE_ID.get()
    if trace_id and "trace_id" not in registro:
        registro["trace_id"] = trace_id
    with open(LOG_FILE, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(registro, ensure_ascii=False) + "\n")


def _trazado_langsmith_activo():
    return os.environ.get("LANGSMITH_TRACING", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _cliente_langsmith():
    global _LANGSMITH_CLIENT, _LANGSMITH_WARNING_EMITIDO
    if not _trazado_langsmith_activo():
        return None

    api_key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    if not api_key:
        if not _LANGSMITH_WARNING_EMITIDO:
            logger.warning(
                "LANGSMITH_TRACING está activo, pero falta LANGSMITH_API_KEY"
            )
            _LANGSMITH_WARNING_EMITIDO = True
        return None

    if _LANGSMITH_CLIENT is None:
        try:
            from langsmith import Client

            _LANGSMITH_CLIENT = Client(api_key=api_key)
        except ImportError:
            if not _LANGSMITH_WARNING_EMITIDO:
                logger.exception(
                    "LangSmith está activado pero el paquete langsmith no está disponible"
                )
                _LANGSMITH_WARNING_EMITIDO = True
            return None
        except Exception:
            logger.exception("No se pudo inicializar el cliente LangSmith")
            return None
    return _LANGSMITH_CLIENT


@contextmanager
def suspender_trazado_automatico():
    """Evita que LangChain envíe prompts o estados completos a LangSmith."""
    if not _trazado_langsmith_activo():
        yield
        return

    try:
        from langsmith import tracing_context
    except ImportError:
        logger.exception(
            "No se pudo desactivar el trazado automático de LangSmith"
        )
        yield
        return

    with tracing_context(enabled=False):
        yield


def _publicar_inicio_langsmith(trace_id, inicio):
    cliente = _cliente_langsmith()
    if cliente is None:
        return
    try:
        cliente.create_run(
            name="ejecucion_agente",
            run_type="chain",
            inputs={"instrumentacion": "metadatos_sin_contenido"},
            id=trace_id,
            start_time=inicio,
            project_name="default",
        )
    except Exception:
        logger.exception("No se pudo crear la traza raíz en LangSmith")


def _publicar_paso_langsmith(trace_id, evento, inicio):
    cliente = _cliente_langsmith()
    if cliente is None or not trace_id:
        return
    run_id = str(uuid.uuid4())
    nombre = evento.get("nombre", evento.get("categoria", "paso"))
    try:
        cliente.create_run(
            name=str(nombre),
            run_type="llm" if evento.get("categoria") == "llm" else "chain",
            inputs={"categoria": evento.get("categoria", "paso")},
            id=run_id,
            parent_run_id=trace_id,
            start_time=inicio,
            project_name="default",
        )
        cliente.update_run(
            run_id=run_id,
            outputs={
                "estado": evento.get("estado"),
                "latencia_ms": evento.get("latencia_ms"),
                "tokens_prompt_aprox": evento.get("tokens_prompt_aprox"),
                "tokens_respuesta_aprox": evento.get("tokens_respuesta_aprox"),
                "tipo_error": evento.get("tipo_error"),
            },
            end_time=datetime.now(timezone.utc),
        )
    except Exception:
        logger.exception("No se pudo publicar un paso en LangSmith")


def _publicar_fin_langsmith(trace_id, estado, fin):
    cliente = _cliente_langsmith()
    if cliente is None or not trace_id:
        return
    resumen = {
        clave: estado.get(clave)
        for clave in (
            "estado",
            "ruta",
            "intencion",
            "escalado",
            "latencia_ms",
            "llm_invocaciones",
            "llm_fallbacks",
            "tokens_prompt_aprox",
            "tokens_respuesta_aprox",
        )
        if clave in estado
    }
    try:
        cliente.update_run(
            run_id=trace_id,
            outputs=resumen,
            end_time=fin,
            error=estado.get("tipo_error"),
        )
        cliente.flush()
    except Exception:
        logger.exception("No se pudo cerrar la traza raíz en LangSmith")


@contextmanager
def contexto_traza(trace_id=None):
    existente = _TRACE_ID.get()
    if existente:
        yield existente
        return

    trace_id = str(trace_id or uuid.uuid4())
    inicio = datetime.now(timezone.utc)
    estado = {
        "llm_invocaciones": 0,
        "llm_fallos": 0,
        "llm_fallbacks": 0,
        "tokens_prompt_aprox": 0,
        "tokens_respuesta_aprox": 0,
    }
    token_id = _TRACE_ID.set(trace_id)
    token_estado = _TRACE_STATE.set(estado)
    _publicar_inicio_langsmith(trace_id, inicio)
    try:
        yield trace_id
    except Exception as error:
        estado["estado"] = "error"
        estado["tipo_error"] = type(error).__name__
        raise
    finally:
        _publicar_fin_langsmith(
            trace_id,
            estado,
            datetime.now(timezone.utc),
        )
        _TRACE_STATE.reset(token_estado)
        _TRACE_ID.reset(token_id)


def obtener_resumen_traza():
    estado = _TRACE_STATE.get()
    if estado is None:
        return {
            "llm_invocaciones": 0,
            "llm_fallos": 0,
            "llm_fallbacks": 0,
            "llm_fallback": False,
            "tokens_prompt_aprox": 0,
            "tokens_respuesta_aprox": 0,
        }
    return {
        **estado,
        "llm_fallback": bool(estado.get("llm_fallbacks", 0)),
    }


def actualizar_resumen_traza(**campos):
    estado = _TRACE_STATE.get()
    if estado is not None:
        estado.update(campos)


def _guardar_paso(evento, inicio):
    trace_id = _TRACE_ID.get()
    registrar_evento({"tipo": "paso", **evento})
    _publicar_paso_langsmith(trace_id, evento, inicio)


@contextmanager
def registrar_paso(nombre, categoria):
    inicio_monotonic = time.perf_counter()
    inicio = datetime.now(timezone.utc)
    try:
        yield
    except Exception as error:
        evento = {
            "categoria": categoria,
            "nombre": nombre,
            "estado": "error",
            "latencia_ms": round((time.perf_counter() - inicio_monotonic) * 1000, 3),
            "tipo_error": type(error).__name__,
        }
        _guardar_paso(evento, inicio)
        raise
    else:
        evento = {
            "categoria": categoria,
            "nombre": nombre,
            "estado": "correcto",
            "latencia_ms": round((time.perf_counter() - inicio_monotonic) * 1000, 3),
        }
        _guardar_paso(evento, inicio)


def _tokens_aproximados(texto):
    return math.ceil(len(str(texto)) / 4) if texto else 0


def invocar_llm(llm, entrada):
    entrada = enmascarar_datos_personales(entrada)
    estado = _TRACE_STATE.get()
    tokens_prompt = _tokens_aproximados(entrada)
    if estado is not None:
        estado["llm_invocaciones"] += 1
    inicio_monotonic = time.perf_counter()
    inicio = datetime.now(timezone.utc)
    try:
        with suspender_trazado_automatico():
            respuesta = llm.invoke(entrada)
    except Exception as error:
        if estado is not None:
            estado["llm_fallos"] += 1
        _guardar_paso(
            {
                "categoria": "llm",
                "nombre": "invoke",
                "estado": "error",
                "latencia_ms": round(
                    (time.perf_counter() - inicio_monotonic) * 1000, 3
                ),
                "tokens_prompt_aprox": tokens_prompt,
                "tokens_respuesta_aprox": 0,
                "tipo_error": type(error).__name__,
            },
            inicio,
        )
        raise

    contenido = getattr(respuesta, "content", respuesta)
    tokens_respuesta = _tokens_aproximados(contenido)
    if estado is not None:
        estado["tokens_prompt_aprox"] += tokens_prompt
        estado["tokens_respuesta_aprox"] += tokens_respuesta
    _guardar_paso(
        {
            "categoria": "llm",
            "nombre": "invoke",
            "estado": "correcto",
            "latencia_ms": round(
                (time.perf_counter() - inicio_monotonic) * 1000, 3
            ),
            "tokens_prompt_aprox": tokens_prompt,
            "tokens_respuesta_aprox": tokens_respuesta,
            "tokens_total_aprox": tokens_prompt + tokens_respuesta,
        },
        inicio,
    )
    return respuesta


def registrar_fallback_llm(causa):
    estado = _TRACE_STATE.get()
    if estado is not None:
        estado["llm_fallbacks"] += 1
    registrar_evento(
        {
            "tipo": "fallback_llm",
            "categoria": "llm",
            "nombre": "fallback_extractivo_o_reglas",
            "estado": "fallback",
            "causa": causa,
        }
    )


def _envolver_nodo(nombre, metodo):
    @wraps(metodo)
    def metodo_instrumentado(self, *args, **kwargs):
        with registrar_paso(nombre, "nodo"):
            return metodo(self, *args, **kwargs)

    return metodo_instrumentado


def _envolver_herramienta(metodo):
    @wraps(metodo)
    def metodo_instrumentado(self, estado, nombre, *args, **kwargs):
        with registrar_paso(nombre, "herramienta"):
            return metodo(self, estado, nombre, *args, **kwargs)

    return metodo_instrumentado


def instrumentar_agente(clase_agente):
    if getattr(clase_agente, "_observabilidad_activa", False):
        return

    for nombre in _NODOS_AGENTE:
        setattr(
            clase_agente,
            nombre,
            _envolver_nodo(nombre[len("_nodo_"):], getattr(clase_agente, nombre)),
        )

    clase_agente._invocar_herramienta = _envolver_herramienta(
        clase_agente._invocar_herramienta
    )
    metodo_original = clase_agente.ejecutar_flujo

    @wraps(metodo_original)
    def ejecutar_con_observabilidad(self, consulta, *args, **kwargs):
        with contexto_traza() as trace_id:
            if not tracemalloc.is_tracing():
                tracemalloc.start()

            tracemalloc.reset_peak()
            inicio = time.perf_counter()
            cpu_inicio = time.process_time()

            try:
                with suspender_trazado_automatico():
                    resultado = metodo_original(self, consulta, *args, **kwargs)
                duracion_ms = (time.perf_counter() - inicio) * 1000
                cpu_ms = (time.process_time() - cpu_inicio) * 1000
                memoria_actual, memoria_pico = tracemalloc.get_traced_memory()
                resumen = obtener_resumen_traza()
                evento = {
                    "tipo": "ejecucion",
                    "trace_id": trace_id,
                    "estado": "correcto",
                    "intencion": resultado.get("intencion", "DESCONOCIDA"),
                    "ruta": resultado.get("ruta", "DESCONOCIDA"),
                    "escalado": bool(resultado.get("escalado", False)),
                    "herramientas": resultado.get("herramientas_usadas", []),
                    "latencia_ms": round(duracion_ms, 3),
                    "cpu_ms": round(cpu_ms, 3),
                    "memoria_actual_mb": round(memoria_actual / 1024 / 1024, 3),
                    "memoria_pico_mb": round(memoria_pico / 1024 / 1024, 3),
                    "respuesta_hash": hashlib.sha256(
                        str(resultado.get("respuesta", "")).encode("utf-8")
                    ).hexdigest(),
                    **resumen,
                }
                registrar_evento(evento)
                actualizar_resumen_traza(
                    estado="correcto",
                    ruta=evento["ruta"],
                    intencion=evento["intencion"],
                    escalado=evento["escalado"],
                    latencia_ms=evento["latencia_ms"],
                )
                return resultado

            except Exception as error:
                duracion_ms = (time.perf_counter() - inicio) * 1000
                registrar_evento(
                    {
                        "tipo": "ejecucion",
                        "trace_id": trace_id,
                        "estado": "error",
                        "tipo_error": type(error).__name__,
                        "latencia_ms": round(duracion_ms, 3),
                        **obtener_resumen_traza(),
                    }
                )
                actualizar_resumen_traza(
                    estado="error",
                    tipo_error=type(error).__name__,
                    latencia_ms=round(duracion_ms, 3),
                )
                raise

    clase_agente.ejecutar_flujo = ejecutar_con_observabilidad
    clase_agente._observabilidad_activa = True
