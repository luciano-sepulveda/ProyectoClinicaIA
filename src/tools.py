import os
import json
import re
from datetime import datetime
from typing import Dict, Any, Callable, Optional

try:
    from pydantic import BaseModel
except ImportError:
    BaseModel = object

try:
    from langchain_core.tools import StructuredTool
except ImportError:
    StructuredTool = None

from src.retriever import buscar_hibrida, formatear_cita, re_rankear

RUTA_CITAS = os.path.join(os.path.dirname(__file__), "..", "data", "citas.json")
DIRECTORIO_REPORTES = os.path.join(os.path.dirname(__file__), "..", "data", "reportes")


def consultar_informacion_clinica(indice: list, consulta: str, sede: str = None) -> str:
    # Consulta informacion clinica y protocolos en el indice documental
    fragmentos = buscar_hibrida(indice, consulta, sede_filtro=sede)
    fragmentos_ordenados = re_rankear(fragmentos)
    if not fragmentos_ordenados:
        return "No se encontro informacion suficiente en los documentos oficiales."
    mejor = fragmentos_ordenados[0]
    return f"{mejor['texto']} {formatear_cita(mejor)}"


def agendar_o_modificar_cita(
    paciente: str,
    especialidad: str,
    fecha_hora: str,
    sede: str = "Providencia",
    accion: str = "crear",
    id_cita: Optional[str] = None,
    ruta_archivo_citas: Optional[str] = None
) -> Dict[str, Any]:
    # Gestiona creacion modificacion o anulacion de citas medicas
    ruta_final = ruta_archivo_citas or RUTA_CITAS
    os.makedirs(os.path.dirname(os.path.abspath(ruta_final)), exist_ok=True)
    citas = []
    if os.path.exists(ruta_final):
        try:
            with open(ruta_final, "r", encoding="utf-8") as archivo:
                citas = json.load(archivo)
        except Exception:
            citas = []

    accion_normalizada = (accion or "crear").lower().strip()

    if accion_normalizada == "anular":
        cita_encontrada = None
        for c in citas:
            coincide = (
                c.get("id_cita") == id_cita
                if id_cita
                else c.get("paciente", "").lower() == paciente.lower()
            )
            if coincide and c.get("estado") != "Anulada":
                c["estado"] = "Anulada"
                c["actualizado_en"] = datetime.now().isoformat()
                cita_encontrada = c
                break
        if not cita_encontrada:
            return {"error": "Cita no encontrada para anular", "estado": "No encontrada"}
        with open(ruta_final, "w", encoding="utf-8") as archivo:
            json.dump(citas, archivo, ensure_ascii=False, indent=2)
        return cita_encontrada

    if accion_normalizada == "modificar":
        cita_encontrada = None
        for c in citas:
            coincide = (
                c.get("id_cita") == id_cita
                if id_cita
                else c.get("paciente", "").lower() == paciente.lower()
            )
            if coincide and c.get("estado") != "Anulada":
                if especialidad:
                    c["especialidad"] = especialidad
                if fecha_hora:
                    c["fecha_hora"] = fecha_hora
                if sede:
                    c["sede"] = sede
                c["estado"] = "Modificada"
                c["actualizado_en"] = datetime.now().isoformat()
                cita_encontrada = c
                break
        if not cita_encontrada:
            return {"error": "Cita no encontrada para modificar", "estado": "No encontrada"}
        with open(ruta_final, "w", encoding="utf-8") as archivo:
            json.dump(citas, archivo, ensure_ascii=False, indent=2)
        return cita_encontrada

    # Accion por defecto: crear cita
    nuevo_id = f"CITA-{len(citas) + 1:04d}"
    nueva_cita = {
        "id_cita": nuevo_id,
        "paciente": paciente,
        "especialidad": especialidad,
        "fecha_hora": fecha_hora,
        "sede": sede,
        "estado": "Confirmada",
        "creado_en": datetime.now().isoformat()
    }
    citas.append(nueva_cita)

    with open(ruta_final, "w", encoding="utf-8") as archivo:
        json.dump(citas, archivo, ensure_ascii=False, indent=2)

    return nueva_cita


def generar_comprobante_cita(datos_cita: Dict[str, Any], directorio_salida: Optional[str] = None) -> str:
    # Genera un comprobante de atencion en archivo de texto
    if "error" in datos_cita:
        return ""
    dir_final = directorio_salida or DIRECTORIO_REPORTES
    os.makedirs(dir_final, exist_ok=True)
    id_cita = datos_cita.get("id_cita", "SIN_ID")
    nombre_archivo = f"comprobante_{id_cita}.txt"
    ruta_archivo = os.path.join(dir_final, nombre_archivo)

    contenido = (
        "========================================\n"
        "      CLINICA VITALIS - COMPROBANTE     \n"
        "========================================\n"
        f"Codigo Cita   : {datos_cita.get('id_cita')}\n"
        f"Paciente      : {datos_cita.get('paciente')}\n"
        f"Especialidad  : {datos_cita.get('especialidad')}\n"
        f"Fecha y Hora  : {datos_cita.get('fecha_hora')}\n"
        f"Sede          : {datos_cita.get('sede')}\n"
        f"Estado        : {datos_cita.get('estado')}\n"
        "========================================\n"
        "Por favor presentarse 15 minutos antes.\n"
    )

    with open(ruta_archivo, "w", encoding="utf-8") as archivo:
        archivo.write(contenido)

    return ruta_archivo


class ConsultaClinicaInput(BaseModel):
    consulta: str
    sede: Optional[str] = None


class AgendarOModificarCitaInput(BaseModel):
    paciente: str
    especialidad: str = ""
    fecha_hora: str = ""
    sede: str = "Providencia"
    accion: str = "crear"
    id_cita: Optional[str] = None


class GenerarComprobanteCitaInput(BaseModel):
    datos_cita: Dict[str, Any]


class PlanificarSolicitudInput(BaseModel):
    consulta: str
    contexto_reciente: str = ""


def crear_herramientas(
    indice: list,
    planificador: Callable[[str, str], Dict[str, Any]],
    ruta_archivo_citas: Optional[str] = None,
    directorio_reportes: Optional[str] = None,
) -> Dict[str, Any]:
    def consultar(consulta: str, sede: Optional[str] = None) -> str:
        return consultar_informacion_clinica(indice, consulta, sede=sede)

    def agendar(
        paciente: str,
        especialidad: str = "",
        fecha_hora: str = "",
        sede: str = "Providencia",
        accion: str = "crear",
        id_cita: Optional[str] = None,
    ) -> Dict[str, Any]:
        return agendar_o_modificar_cita(
            paciente=paciente,
            especialidad=especialidad,
            fecha_hora=fecha_hora,
            sede=sede,
            accion=accion,
            id_cita=id_cita,
            ruta_archivo_citas=ruta_archivo_citas,
        )

    def comprobante(datos_cita: Dict[str, Any]) -> str:
        return generar_comprobante_cita(
            datos_cita, directorio_salida=directorio_reportes
        )

    def planificar(consulta: str, contexto_reciente: str = "") -> Dict[str, Any]:
        return planificador(consulta, contexto_reciente)

    definiciones = (
        (
            "consultar_informacion_clinica",
            "Busca información documental clínica y administrativa; no realiza diagnósticos.",
            consultar,
            ConsultaClinicaInput,
        ),
        (
            "agendar_o_modificar_cita",
            "Crea, modifica o anula una cita usando los datos proporcionados.",
            agendar,
            AgendarOModificarCitaInput,
        ),
        (
            "generar_comprobante_cita",
            "Genera el comprobante de una cita ya gestionada.",
            comprobante,
            GenerarComprobanteCitaInput,
        ),
        (
            "planificar_solicitud",
            "Clasifica una solicitud y propone datos faltantes y pasos.",
            planificar,
            PlanificarSolicitudInput,
        ),
    )
    herramientas = {}
    for nombre, descripcion, funcion, esquema in definiciones:
        if StructuredTool is not None:
            herramientas[nombre] = StructuredTool.from_function(
                func=funcion,
                name=nombre,
                description=descripcion,
                args_schema=esquema,
            )
        else:
            herramientas[nombre] = funcion
    return herramientas
