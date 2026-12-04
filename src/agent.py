import os
import re
import logging
import json
from typing import Dict, Any, List, Optional, Tuple, TypedDict
from src.tools import crear_herramientas
from src.memory import SistemaMemoriaClinica
from src.llm import get_llm
from src.retriever import buscar_hibrida, formatear_cita, re_rankear
from src import prompts
from src.observability import (
    instrumentar_agente,
    invocar_llm,
    registrar_fallback_llm,
    suspender_trazado_automatico,
)
from src.seguridad import (
    RESPUESTA_INYECCION_BLOQUEADA,
    filtrar_entrada,
    filtrar_salida,
    enmascarar_datos_personales,
)

logger = logging.getLogger(__name__)

try:
    from langgraph.graph import END, StateGraph
except ImportError:
    END = None
    StateGraph = None


def cargar_entorno():
    ruta_env = os.path.join(os.path.dirname(__file__), "..", ".env")
    if os.path.exists(ruta_env):
        with open(ruta_env, "r", encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if linea and not linea.startswith("#") and "=" in linea:
                    clave, valor = linea.split("=", 1)
                    os.environ.setdefault(clave.strip(), valor.strip())

cargar_entorno()

LIMITE_GIROS_CONFIG = int(os.environ.get("LIMITE_GIROS_MEMORIA", "10"))
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "simulado")

# Regex con \b y palabras intermedias entre dolor y fuerte/intenso/pecho, agregando "me cuesta respirar"
PATRONES_URGENCIA = [
    r"\bdolor\b(?:\s+\w+){0,3}\s+\b(?:fuerte|intenso)\b",
    r"\bdolor\b(?:\s+\w+){0,4}\s+\bpecho\b",
    r"\burgencia\b",
    r"\bsangrado\b",
    r"\bdesmayo\b",
    r"\bno\s+puedo\s+respirar\b",
    r"\bme\s+cuesta\s+respirar\b",
    r"\bdificultad\s+para\s+respirar\b",
    r"\bconvulsi[oó]n\b",
    r"\bemergencia\b",
    r"\basfixia\b",
    r"\binfarto\b",
]

PATRONES_RESERVA = [
    r"\bhora\b",
    r"\bcita\b",
    r"\bagendar\b",
    r"\breservar\b",
    r"\bmodificar\b",
    r"\banular\b",
    r"\bcancelar\b",
]

ESPECIALIDADES_CONOCIDAS = [
    "dermatologia", "dermatología", "cardiologia", "cardiología",
    "pediatria", "pediatría", "medicina general", "oftalmologia", "oftalmología",
    "ginecologia", "ginecología", "traumatologia", "traumatología"
]

SEDES_CONOCIDAS = ["providencia", "las condes"]

MENSAJE_URGENCIA = (
    "PROTOCOLO DE EMERGENCIA ACTIVADO: Tu consulta presenta senales de alerta medica. "
    "Por favor acude de inmediato al servicio de urgencias mas cercano o comunicate al 131."
)

MENSAJE_SIN_INFORMACION = (
    "No tengo informacion suficiente sobre esto en mis fuentes oficiales; "
    "te derivare con un miembro de nuestro equipo."
)


def detectar_urgencia(consulta: str) -> bool:
    # Evalua presencia de sintomas criticos mediante regex con limites de palabra
    consulta_lower = consulta.lower()
    for patron in PATRONES_URGENCIA:
        coincidencia = re.search(patron, consulta_lower)
        if coincidencia and not re.search(
            r"\b(?:no|nunca|sin)\b(?:\s+\w+){0,3}\s*$",
            consulta_lower[:coincidencia.start()],
        ):
            return True
    return False


def extraer_datos_cita(texto: str) -> Dict[str, Optional[str]]:
    # Extrae especialidad fecha y sede reconociendo variantes con o sin tilde
    texto_lower = texto.lower()
    especialidad_encontrada = None
    for esp in ESPECIALIDADES_CONOCIDAS:
        if esp in texto_lower:
            especialidad_encontrada = esp.capitalize()
            break

    sede_encontrada = None
    for sede in SEDES_CONOCIDAS:
        if sede in texto_lower:
            sede_encontrada = "Providencia" if "providencia" in sede else "Las Condes"
            break

    # Soporta manana con o sin ñ y dias de la semana
    match_fecha = re.search(
        r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}:\d{2}|mañana|manana|lunes|martes|miercoles|miércoles|jueves|viernes|sabado|sábado)\b",
        texto_lower
    )
    fecha_encontrada = match_fecha.group(1) if match_fecha else None

    return {
        "especialidad": especialidad_encontrada,
        "fecha_hora": fecha_encontrada,
        "sede": sede_encontrada
    }


def _clasificar_intencion_reglas(consulta: str, contexto_reciente: str = "") -> str:
    if detectar_urgencia(consulta):
        return "RUTA_A_URGENCIA"

    consulta_lower = consulta.lower()
    if re.search(
        r"\b(?:a\s+)?qu[eé]\s+hora\s+(?:abren|abre|atienden|atiende|cierran|cierra|funcionan)\b",
        consulta_lower,
    ):
        return "RUTA_C_CONSULTA"

    lineas = [linea.strip() for linea in contexto_reciente.strip().split("\n") if linea.strip()]
    ultimo_mensaje = lineas[-1] if lineas else ""
    if "para coordinar su cita necesito" in ultimo_mensaje.lower():
        return "RUTA_B_RESERVA"

    if any(re.search(patron, consulta_lower) for patron in PATRONES_RESERVA):
        return "RUTA_B_RESERVA"
    return "RUTA_C_CONSULTA"


def _planificar_por_reglas(
    consulta: str,
    contexto_reciente: str = "",
) -> Dict[str, Any]:
    intencion = _clasificar_intencion_reglas(consulta, contexto_reciente)
    datos_faltantes = []
    pasos = []
    if intencion == "RUTA_B_RESERVA":
        lineas = [linea.strip() for linea in contexto_reciente.strip().split("\n") if linea.strip()]
        texto = " ".join(lineas[-2:] + [consulta])
        datos = extraer_datos_cita(texto)
        if not datos["especialidad"]:
            datos_faltantes.append("especialidad")
        if not datos["fecha_hora"]:
            datos_faltantes.append("fecha_hora")
        if not datos["sede"]:
            datos_faltantes.append("sede")
        pasos = ["validar datos de la cita", "gestionar la cita", "generar comprobante"]
    else:
        pasos = ["buscar información documental", "responder con fuentes"]
    return {
        "intencion": intencion,
        "datos_faltantes": datos_faltantes,
        "pasos": pasos,
    }


def planificar_solicitud(
    consulta: str,
    contexto_reciente: str = "",
) -> Dict[str, Any]:
    entrada = filtrar_entrada(consulta)
    if not entrada["permitido"]:
        return {
            "intencion": "RUTA_C_CONSULTA",
            "datos_faltantes": [],
            "pasos": ["bloquear la solicitud por seguridad"],
        }
    consulta = entrada["texto"]
    contexto_reciente = enmascarar_datos_personales(contexto_reciente)
    try:
        llm = get_llm()
        if llm is not None:
            contenido = _contenido_llm(
                invocar_llm(
                    llm,
                    prompts.PLANIFICACION_PROMPT_TEMPLATE.format(
                        consulta=consulta,
                        contexto_reciente=contexto_reciente,
                    )
                )
            ).strip()
            contenido = re.sub(r"^```(?:json)?\s*|\s*```$", "", contenido)
            plan = json.loads(contenido)
            if (
                plan.get("intencion") not in ("RUTA_B_RESERVA", "RUTA_C_CONSULTA")
                or not isinstance(plan.get("datos_faltantes"), list)
                or not isinstance(plan.get("pasos"), list)
            ):
                raise ValueError("El plan del LLM no cumple el esquema esperado")
            return {
                "intencion": plan["intencion"],
                "datos_faltantes": [str(item) for item in plan["datos_faltantes"]],
                "pasos": [str(item) for item in plan["pasos"]],
            }
        registrar_fallback_llm("modelo_no_disponible")
    except Exception as error:
        logger.error(
            "No se pudo planificar con el LLM; se aplican reglas locales (%s)",
            type(error).__name__,
        )
        registrar_fallback_llm("error_planificacion")
    return _planificar_por_reglas(consulta, contexto_reciente)


class EstadoAgente(TypedDict, total=False):
    consulta: str
    consulta_busqueda: str
    contexto_previo: str
    contexto_fundamentado: str
    paciente: str
    sede: Optional[str]
    datos_adicionales: Dict[str, Any]
    ruta_archivo_citas: Optional[str]
    directorio_reportes: Optional[str]
    herramientas: Dict[str, Any]
    antecedentes: List[Dict[str, Any]]
    plan: Dict[str, Any]
    intencion: str
    ruta: str
    respuesta: str
    escalado: bool
    herramientas_usadas: List[str]
    detalles: Dict[str, Any]
    rag_intentos: int
    rag_encontrado: bool
    entrada_bloqueada: bool

class AgenteClinicaVitalis:
    # Agente orquestador clinico con planificacion rutas adaptativas y memoria
    def __init__(
        self,
        indice: List[Dict[str, Any]],
        memoria: Optional[SistemaMemoriaClinica] = None,
        limite_giros: int = LIMITE_GIROS_CONFIG
    ):
        self.indice = indice
        self.memoria = memoria or SistemaMemoriaClinica(limite_giros=limite_giros)
        self.system_prompt = prompts.SYSTEM_PROMPT
        self.herramientas = crear_herramientas(self.indice, planificar_solicitud)
        self._grafo = self._construir_grafo()

    def clasificar_intencion(self, consulta: str, contexto_reciente: str = "") -> str:
        return _clasificar_intencion_reglas(consulta, contexto_reciente)

    def ejecutar_flujo(
        self,
        consulta: str,
        sede: Optional[str] = None,
        paciente: str = "Paciente General",
        datos_adicionales: Optional[Dict[str, Any]] = None,
        ruta_archivo_citas: Optional[str] = None,
        directorio_reportes: Optional[str] = None
    ) -> Dict[str, Any]:
        consulta = enmascarar_datos_personales(consulta)
        contexto_previo = enmascarar_datos_personales(
            self.memoria.obtener_contexto_reciente()
        )
        self.memoria.registrar_mensaje("Paciente", consulta)
        estado: EstadoAgente = {
            "consulta": consulta,
            "consulta_busqueda": consulta,
            "contexto_previo": contexto_previo,
            "paciente": paciente,
            "sede": sede,
            "datos_adicionales": datos_adicionales or {},
            "ruta_archivo_citas": ruta_archivo_citas,
            "directorio_reportes": directorio_reportes,
            "herramientas": crear_herramientas(
                self.indice,
                planificar_solicitud,
                ruta_archivo_citas,
                directorio_reportes,
            ),
            "antecedentes": self.memoria.largo_plazo.buscar_antecedentes(paciente),
            "herramientas_usadas": [],
            "detalles": {},
            "rag_intentos": 0,
            "rag_encontrado": False,
        }
        resultado = (
            self._grafo.invoke(estado)
            if self._grafo is not None
            else self._ejecutar_sin_langgraph(estado)
        )
        return {
            clave: resultado[clave]
            for clave in (
                "intencion",
                "ruta",
                "respuesta",
                "escalado",
                "herramientas_usadas",
                "detalles",
            )
        }

    def _construir_grafo(self):
        if StateGraph is None:
            return None

        grafo = StateGraph(EstadoAgente)
        grafo.add_node("guardia_urgencia", self._nodo_guardia_urgencia)
        grafo.add_node("filtrar_entrada", self._nodo_filtrar_entrada)
        grafo.add_node("planificar", self._nodo_planificar)
        grafo.add_node("reservar", self._nodo_reservar)
        grafo.add_node("consultar_rag", self._nodo_consultar_rag)
        grafo.add_node("derivar_humano", self._nodo_derivar_humano)
        grafo.add_node("responder", self._nodo_responder)
        grafo.add_node("guardar_memoria", self._nodo_guardar_memoria)
        grafo.set_entry_point("guardia_urgencia")
        grafo.add_conditional_edges(
            "guardia_urgencia",
            self._despues_guardia_urgencia,
            {"filtrar_entrada": "filtrar_entrada", "responder": "responder"},
        )
        grafo.add_conditional_edges(
            "filtrar_entrada",
            self._despues_filtrar_entrada,
            {"planificar": "planificar", "responder": "responder"},
        )
        grafo.add_conditional_edges(
            "planificar",
            self._despues_planificar,
            {
                "reservar": "reservar",
                "consultar_rag": "consultar_rag",
                "derivar_humano": "derivar_humano",
            },
        )
        grafo.add_conditional_edges(
            "consultar_rag",
            self._despues_consulta_rag,
            {
                "consultar_rag": "consultar_rag",
                "derivar_humano": "derivar_humano",
                "responder": "responder",
            },
        )
        grafo.add_edge("reservar", "responder")
        grafo.add_edge("derivar_humano", "responder")
        grafo.add_edge("responder", "guardar_memoria")
        grafo.add_edge("guardar_memoria", END)
        return grafo.compile()

    def _ejecutar_sin_langgraph(self, estado: EstadoAgente) -> EstadoAgente:
        nodos = {
            "guardia_urgencia": self._nodo_guardia_urgencia,
            "filtrar_entrada": self._nodo_filtrar_entrada,
            "planificar": self._nodo_planificar,
            "reservar": self._nodo_reservar,
            "consultar_rag": self._nodo_consultar_rag,
            "derivar_humano": self._nodo_derivar_humano,
            "responder": self._nodo_responder,
            "guardar_memoria": self._nodo_guardar_memoria,
        }
        nodo = "guardia_urgencia"
        while nodo != "fin":
            estado.update(nodos[nodo](estado))
            if nodo == "guardia_urgencia":
                nodo = self._despues_guardia_urgencia(estado)
            elif nodo == "filtrar_entrada":
                nodo = self._despues_filtrar_entrada(estado)
            elif nodo == "planificar":
                nodo = self._despues_planificar(estado)
            elif nodo == "consultar_rag":
                nodo = self._despues_consulta_rag(estado)
            elif nodo in ("reservar", "derivar_humano"):
                nodo = "responder"
            elif nodo == "responder":
                nodo = "guardar_memoria"
            else:
                nodo = "fin"
        return estado

    def _nodo_guardia_urgencia(self, estado: EstadoAgente) -> Dict[str, Any]:
        if not detectar_urgencia(estado["consulta"]):
            return {}
        return {
            "intencion": "RUTA_A_URGENCIA",
            "respuesta": MENSAJE_URGENCIA,
            "escalado": True,
            "herramientas_usadas": ["ProtocoloEmergencia"],
            "detalles": {},
        }

    def _despues_guardia_urgencia(self, estado: EstadoAgente) -> str:
        return (
            "responder"
            if detectar_urgencia(estado["consulta"])
            else "filtrar_entrada"
        )

    def _nodo_filtrar_entrada(self, estado: EstadoAgente) -> Dict[str, Any]:
        resultado = filtrar_entrada(estado["consulta"])
        if not resultado["permitido"]:
            return {
                "consulta": resultado["texto"],
                "consulta_busqueda": resultado["texto"],
                "intencion": "RUTA_C_CONSULTA",
                "respuesta": RESPUESTA_INYECCION_BLOQUEADA,
                "escalado": False,
                "entrada_bloqueada": True,
                "herramientas_usadas": ["FiltroSeguridadEntrada"],
                "detalles": {
                    "seguridad": {
                        "bloqueado": True,
                        "motivo": resultado["motivo"],
                    }
                },
            }
        return {
            "consulta": resultado["texto"],
            "consulta_busqueda": resultado["texto"],
            "entrada_bloqueada": False,
        }

    def _despues_filtrar_entrada(self, estado: EstadoAgente) -> str:
        return "responder" if estado.get("entrada_bloqueada", False) else "planificar"

    def _nodo_planificar(self, estado: EstadoAgente) -> Dict[str, Any]:
        plan = self._invocar_herramienta(
            estado,
            "planificar_solicitud",
            {
                "consulta": estado["consulta"],
                "contexto_reciente": estado["contexto_previo"],
            },
        )
        if isinstance(plan, str):
            plan = json.loads(plan)
        if not isinstance(plan, dict):
            plan = _planificar_por_reglas(
                estado["consulta"], estado["contexto_previo"]
            )
        return {"plan": plan, "intencion": plan["intencion"]}

    def _despues_planificar(self, estado: EstadoAgente) -> str:
        intencion = estado["plan"]["intencion"]
        if intencion == "RUTA_B_RESERVA":
            return "reservar"
        if intencion == "RUTA_C_CONSULTA":
            return "consultar_rag"
        return "derivar_humano"

    def _nodo_reservar(self, estado: EstadoAgente) -> Dict[str, Any]:
        consulta = estado["consulta"]
        datos_adicionales = estado["datos_adicionales"]
        consulta_lower = consulta.lower()
        accion = datos_adicionales.get("accion")
        if not accion:
            if "anular" in consulta_lower or "cancelar" in consulta_lower:
                accion = "anular"
            elif "modificar" in consulta_lower or "cambiar" in consulta_lower:
                accion = "modificar"
            else:
                accion = "crear"

        id_cita = datos_adicionales.get("id_cita")
        if not id_cita:
            match_id = re.search(r"\bCITA-\d+\b", consulta, re.IGNORECASE)
            id_cita = match_id.group(0).upper() if match_id else None

        if accion == "anular":
            cita = self._invocar_herramienta(
                estado,
                "agendar_o_modificar_cita",
                {
                    "paciente": estado["paciente"],
                    "accion": "anular",
                    "id_cita": id_cita,
                },
            )
            if "error" in cita:
                respuesta = self._solicitar_codigo_cita()
            else:
                respuesta = (
                    f"Su cita ha sido anulada exitosamente para el paciente "
                    f"{estado['paciente']}."
                )
            return {
                "respuesta": respuesta,
                "escalado": False,
                "herramientas_usadas": ["AgendarOModificarCita"],
                "detalles": {"cita": cita},
            }

        lineas = [
            linea.strip()
            for linea in estado["contexto_previo"].strip().split("\n")
            if linea.strip()
        ]
        texto_contexto = " ".join(lineas[-2:] + [consulta])
        extraidos = extraer_datos_cita(consulta)
        extraidos_contexto = extraer_datos_cita(texto_contexto)
        especialidad = (
            datos_adicionales.get("especialidad")
            or extraidos["especialidad"]
            or extraidos_contexto["especialidad"]
        )
        fecha_hora = (
            datos_adicionales.get("fecha_hora")
            or extraidos["fecha_hora"]
            or extraidos_contexto["fecha_hora"]
        )
        sede_cita = (
            estado["sede"]
            or datos_adicionales.get("sede")
            or extraidos["sede"]
            or extraidos_contexto["sede"]
        )
        faltantes = []
        if not especialidad:
            faltantes.append("la especialidad medica")
        if not fecha_hora:
            faltantes.append("la fecha y hora de preferencia")
        if not sede_cita:
            faltantes.append("la sede (Providencia o Las Condes)")
        if faltantes and accion == "crear":
            return {
                "respuesta": (
                    "Para coordinar su cita necesito que por favor me indique: "
                    f"{', '.join(faltantes)}."
                ),
                "escalado": False,
                "herramientas_usadas": ["SolicitudDatosFaltantes"],
                "detalles": {"faltantes": faltantes},
            }

        cita = self._invocar_herramienta(
            estado,
            "agendar_o_modificar_cita",
            {
                "paciente": estado["paciente"],
                "especialidad": especialidad or "Medicina General",
                "fecha_hora": fecha_hora or "Fecha coordinada",
                "sede": sede_cita or "Providencia",
                "accion": accion,
                "id_cita": id_cita,
            },
        )
        if "error" in cita:
            respuesta = (
                self._solicitar_codigo_cita()
                if accion == "modificar"
                else f"No fue posible gestionar su cita médica: {cita['error']}."
            )
            return {
                "respuesta": respuesta,
                "escalado": False,
                "herramientas_usadas": ["AgendarOModificarCita"],
                "detalles": {"cita": cita},
            }

        ruta_reporte = self._invocar_herramienta(
            estado, "generar_comprobante_cita", {"datos_cita": cita}
        )
        self.memoria.largo_plazo.guardar_antecedente(
            paciente=estado["paciente"],
            clave="ultima_cita",
            valor=(
                f"{cita.get('especialidad')} el {cita.get('fecha_hora')} "
                f"en sede {cita.get('sede')}"
            ),
        )
        respuesta = (
            f"Cita confirmada con exito. Codigo: {cita['id_cita']} para "
            f"{cita['especialidad']} el {cita['fecha_hora']} en sede {cita['sede']}. "
            f"Comprobante generado en: {ruta_reporte}"
        )
        return {
            "respuesta": respuesta,
            "escalado": False,
            "herramientas_usadas": [
                "AgendarOModificarCita",
                "GenerarComprobanteCita",
            ],
            "detalles": {"cita": cita, "comprobante": ruta_reporte},
        }

    def _solicitar_codigo_cita(self) -> str:
        return (
            "No encontré la cita solicitada. Por favor, indícame el código de cita "
            "(por ejemplo, CITA-0001) para buscarla."
        )

    def _nodo_consultar_rag(self, estado: EstadoAgente) -> Dict[str, Any]:
        respuesta_rag = self._invocar_herramienta(
            estado,
            "consultar_informacion_clinica",
            {
                "consulta": estado["consulta_busqueda"],
                "sede": estado["sede"],
            },
        )
        if "No se encontro informacion suficiente" in respuesta_rag:
            if estado.get("rag_intentos", 0) == 0:
                consulta_reformulada = self._reformular_consulta(
                    estado, estado["consulta_busqueda"]
                )
                return {
                    "consulta_busqueda": consulta_reformulada,
                    "rag_intentos": 1,
                    "rag_encontrado": False,
                }
            return {"rag_intentos": 2, "rag_encontrado": False}

        antecedentes = estado["antecedentes"]
        recordatorios = [
            f"{item['clave'].replace('_', ' ')}: {item['valor']}"
            for item in antecedentes
        ]
        contexto_antecedentes = (
            f"[Nota de antecedentes del paciente: {'; '.join(recordatorios)}] "
            if recordatorios
            else ""
        )
        respuesta_final = f"{contexto_antecedentes}{respuesta_rag}"
        respuesta_final, contexto_fundamentado = self._generar_respuesta_rag(
            estado,
            respuesta_final,
            estado["consulta_busqueda"],
            respuesta_rag,
        )
        return {
            "respuesta": respuesta_final,
            "escalado": False,
            "rag_encontrado": True,
            "contexto_fundamentado": contexto_fundamentado,
            "herramientas_usadas": ["ConsultarInformacionClinica"],
            "detalles": {"antecedentes": antecedentes},
        }

    def _reformular_consulta(
        self,
        estado: EstadoAgente,
        consulta: str,
    ) -> str:
        try:
            llm = get_llm()
            if llm is not None:
                reformulada = _contenido_llm(
                    invocar_llm(
                        llm,
                        prompts.QUERY_REWRITE_PROMPT_TEMPLATE.format(
                            input_paciente=(
                                f"Historial reciente:\n{estado['contexto_previo']}\n"
                                f"Consulta actual: {consulta}"
                            )
                        )
                    )
                ).strip()
                if reformulada:
                    return reformulada
                registrar_fallback_llm("reformulacion_vacia")
            else:
                registrar_fallback_llm("modelo_no_disponible")
        except Exception as error:
            logger.error(
                "Falló la reformulación de consulta; se usan reglas locales (%s)",
                type(error).__name__,
            )
            registrar_fallback_llm("error_reformulacion")
        return self._reformular_por_reglas(consulta)

    def _reformular_por_reglas(self, consulta: str) -> str:
        palabras_genericas = {
            "que", "cual", "cuanto", "cuanta", "donde", "como", "necesito",
            "saber", "informacion", "consulta", "por", "favor", "sobre",
        }
        palabras = re.findall(r"[a-záéíóúñ0-9]+", consulta.lower())
        reformulada = " ".join(
            palabra for palabra in palabras if palabra not in palabras_genericas
        )
        return reformulada or consulta

    def _generar_respuesta_rag(
        self,
        estado: EstadoAgente,
        respuesta_extractiva: str,
        consulta: str,
        contexto_fundamentado: str,
    ) -> Tuple[str, str]:
        try:
            llm = get_llm()
            if llm is None:
                registrar_fallback_llm("modelo_no_disponible")
                return respuesta_extractiva, contexto_fundamentado

            contexto_historial = "\n".join(
                f"{turno['rol']}: {turno['contenido']}"
                for turno in self.memoria.corto_plazo.obtener_historial()[-6:]
            )
            contexto_largo_plazo = "\n".join(
                f"{item['clave'].replace('_', ' ')}: {item['valor']}"
                for item in estado["antecedentes"]
            )
            consulta_reformulada = _contenido_llm(
                invocar_llm(
                    llm,
                    prompts.QUERY_REWRITE_PROMPT_TEMPLATE.format(
                        input_paciente=(
                            f"Historial reciente:\n{contexto_historial}\n"
                            f"Antecedentes:\n{contexto_largo_plazo}\n"
                            f"Consulta actual: {consulta}"
                        )
                    )
                )
            ).strip()
            if not consulta_reformulada:
                registrar_fallback_llm("reformulacion_vacia")
                return respuesta_extractiva

            fragmentos = re_rankear(
                buscar_hibrida(
                    self.indice,
                    consulta_reformulada,
                    sede_filtro=estado["sede"],
                    top_k=3,
                )
            )[:3]
            if not fragmentos:
                registrar_fallback_llm("sin_fragmentos_reformulados")
                return respuesta_extractiva, contexto_fundamentado

            contexto_recuperado = "\n\n".join(
                _formatear_fragmento(fragmento) for fragmento in fragmentos
            )
            prompt_generacion = (
                f"{prompts.SYSTEM_PROMPT}\n\n"
                "El historial y los antecedentes solo ayudan a resolver referencias "
                "conversacionales; toda información factual de la respuesta debe estar "
                "respaldada por los fragmentos recuperados.\n\n"
                f"Historial reciente:\n{contexto_historial}\n\n"
                f"Antecedentes del paciente:\n{contexto_largo_plazo}\n\n"
                + prompts.GENERATION_PROMPT_TEMPLATE.format(
                    contexto_recuperado=contexto_recuperado,
                    pregunta_paciente=consulta,
                )
            )
            respuesta_llm = _contenido_llm(
                invocar_llm(llm, prompt_generacion)
            ).strip()
            citas_validas = any(
                formatear_cita(fragmento) in respuesta_llm
                for fragmento in fragmentos
            )
            contiene_lenguaje_diagnostico = re.search(
                r"\b(?:usted tiene|le recomiendo tomar)\b",
                respuesta_llm,
                re.IGNORECASE,
            )
            if citas_validas and not contiene_lenguaje_diagnostico:
                recordatorios = [
                    f"{item['clave'].replace('_', ' ')}: {item['valor']}"
                    for item in estado["antecedentes"]
                ]
                contexto_antecedentes = (
                    f"[Nota de antecedentes del paciente: {'; '.join(recordatorios)}] "
                    if recordatorios
                    else ""
                )
                return (
                    f"{contexto_antecedentes}{respuesta_llm}",
                    contexto_recuperado,
                )
            logger.warning(
                "Se descarta respuesta LLM por falta de cita válida o lenguaje diagnóstico"
            )
            registrar_fallback_llm("respuesta_llm_no_valida")
        except Exception as error:
            logger.error(
                "Falló la generación LLM; se usa la respuesta extractiva (%s)",
                type(error).__name__,
            )
            registrar_fallback_llm("error_generacion")
        return respuesta_extractiva, contexto_fundamentado

    def _despues_consulta_rag(self, estado: EstadoAgente) -> str:
        if estado.get("rag_encontrado", False):
            return "responder"
        if estado.get("rag_intentos", 0) < 2:
            return "consultar_rag"
        return "derivar_humano"

    def _nodo_derivar_humano(self, estado: EstadoAgente) -> Dict[str, Any]:
        return {
            "intencion": "RUTA_C_CONSULTA",
            "respuesta": MENSAJE_SIN_INFORMACION,
            "escalado": True,
            "herramientas_usadas": ["ConsultarInformacionClinica"],
            "detalles": {"antecedentes": estado.get("antecedentes", [])},
        }

    def _nodo_responder(self, estado: EstadoAgente) -> Dict[str, Any]:
        rutas = {
            "RUTA_A_URGENCIA": "Ruta A (Urgencia/Sintomas)",
            "RUTA_B_RESERVA": "Ruta B (Reserva/Modificacion)",
            "RUTA_C_CONSULTA": "Ruta C (Dudas/Protocolos)",
        }
        resultado_seguridad = filtrar_salida(
            estado.get("respuesta", ""),
            estado.get("contexto_fundamentado", ""),
        )
        if not resultado_seguridad["permitido"]:
            detalles = dict(estado.get("detalles", {}))
            detalles["seguridad"] = {
                "bloqueado": True,
                "motivo": resultado_seguridad["motivo"],
            }
            herramientas = list(estado.get("herramientas_usadas", []))
            if "FiltroSeguridadSalida" not in herramientas:
                herramientas.append("FiltroSeguridadSalida")
            return {
                "ruta": rutas.get(estado["intencion"], "Derivacion a humano"),
                "respuesta": resultado_seguridad["texto"],
                "escalado": estado.get("escalado", False),
                "herramientas_usadas": herramientas,
                "detalles": detalles,
            }
        return {"ruta": rutas.get(estado["intencion"], "Derivacion a humano")}

    def _nodo_guardar_memoria(self, estado: EstadoAgente) -> Dict[str, Any]:
        self.memoria.registrar_mensaje("Agente", estado["respuesta"])
        return {}

    def _invocar_herramienta(
        self,
        estado: EstadoAgente,
        nombre: str,
        argumentos: Dict[str, Any],
    ) -> Any:
        herramienta = estado["herramientas"][nombre]
        if hasattr(herramienta, "invoke"):
            with suspender_trazado_automatico():
                return herramienta.invoke(argumentos)
        return herramienta(**argumentos)


def _contenido_llm(respuesta: Any) -> str:
    contenido = getattr(respuesta, "content", respuesta)
    if not isinstance(contenido, str):
        raise TypeError("El LLM debe devolver contenido de texto")
    return contenido


def _formatear_fragmento(fragmento: Dict[str, Any]) -> str:
    return f"{formatear_cita(fragmento)}\n{fragmento.get('texto', '')}"


def procesar_consulta(indice: List[Dict[str, Any]], consulta: str, sede: Optional[str] = None) -> Dict[str, Any]:
    # Compatibilidad con flujos y pruebas anteriores
    agente = AgenteClinicaVitalis(indice=indice)
    resultado = agente.ejecutar_flujo(consulta, sede=sede)
    return {
        "respuesta": resultado["respuesta"],
        "escalado": resultado["escalado"],
        "chunks_usados": ["herramienta_ejecutada"] if not resultado["escalado"] else []
    }


instrumentar_agente(AgenteClinicaVitalis)
