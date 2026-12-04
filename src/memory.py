import os
import json
import re
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Optional

RUTA_MEMORIA_LARGO_PLAZO = os.path.join(os.path.dirname(__file__), "..", "data", "memoria_largo_plazo.json")
logger = logging.getLogger(__name__)


class MemoriaCortoPlazo:
    # Gestor de memoria a corto plazo para ventana de conversacion activa
    def __init__(self, limite_giros: int = 10):
        self.limite_giros = limite_giros
        self.historial: List[Dict[str, str]] = []

    def agregar_interaccion(self, rol: str, contenido: str):
        self.historial.append({"rol": rol, "contenido": contenido})
        if len(self.historial) > self.limite_giros * 2:
            self.historial = self.historial[-self.limite_giros * 2:]

    def obtener_historial(self) -> List[Dict[str, str]]:
        return list(self.historial)

    def limpiar(self):
        self.historial.clear()


class MemoriaLargoPlazo:
    # Gestor de memoria a largo plazo persistente en disco JSON
    def __init__(
        self,
        ruta_archivo: Optional[str] = None,
        retencion_dias: Optional[int] = None,
    ):
        self.ruta_archivo = ruta_archivo or RUTA_MEMORIA_LARGO_PLAZO
        if retencion_dias is None:
            valor_retencion = os.environ.get(
                "RETENCION_ANTECEDENTES_DIAS",
                "90",
            )
            try:
                retencion_dias = int(valor_retencion)
            except ValueError as error:
                raise ValueError(
                    "RETENCION_ANTECEDENTES_DIAS debe ser un entero positivo"
                ) from error
        if retencion_dias < 1:
            raise ValueError(
                "RETENCION_ANTECEDENTES_DIAS debe ser un entero positivo"
            )
        self.retencion_dias = retencion_dias
        self.registros: List[Dict[str, Any]] = []
        self.registros = self._cargar()

    def _cargar(self) -> List[Dict[str, Any]]:
        if os.path.exists(self.ruta_archivo):
            try:
                with open(self.ruta_archivo, "r", encoding="utf-8") as archivo:
                    registros = json.load(archivo)
            except Exception:
                return []
            if not isinstance(registros, list):
                raise ValueError("La memoria persistida debe contener una lista")
            self.registros = registros
            self._expirar_registros()
            return self.registros
        return []

    def _expirar_registros(self):
        fecha_limite = datetime.now(timezone.utc) - timedelta(
            days=self.retencion_dias
        )
        vigentes = []
        eliminados = 0
        for registro in self.registros:
            marca_tiempo = registro.get("actualizado_en") or registro.get(
                "creado_en"
            )
            if not marca_tiempo:
                eliminados += 1
                continue
            try:
                fecha_registro = datetime.fromisoformat(
                    str(marca_tiempo).replace("Z", "+00:00")
                )
                if fecha_registro.tzinfo is None:
                    fecha_registro = fecha_registro.replace(tzinfo=timezone.utc)
                fecha_registro = fecha_registro.astimezone(timezone.utc)
            except (TypeError, ValueError):
                eliminados += 1
                continue
            if fecha_registro > fecha_limite:
                vigentes.append(registro)
            else:
                eliminados += 1

        if eliminados:
            self.registros = vigentes
            self._guardar()
            logger.info(
                "Se eliminaron %s antecedentes vencidos o sin fecha de retención",
                eliminados,
            )

    def _guardar(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.ruta_archivo)), exist_ok=True)
        with open(self.ruta_archivo, "w", encoding="utf-8") as archivo:
            json.dump(self.registros, archivo, ensure_ascii=False, indent=2)

    def guardar_antecedente(self, paciente: str, clave: str, valor: str):
        self._expirar_registros()
        ahora = datetime.now(timezone.utc).isoformat()
        registro = {
            "paciente": paciente.lower().strip(),
            "clave": clave.lower().strip(),
            "valor": valor.strip(),
            "actualizado_en": ahora,
        }
        for item in self.registros:
            if item["paciente"] == registro["paciente"] and item["clave"] == registro["clave"]:
                item["valor"] = registro["valor"]
                item["actualizado_en"] = ahora
                self._guardar()
                return
        self.registros.append(registro)
        self._guardar()

    def eliminar_antecedentes_paciente(self, paciente: str) -> int:
        self._expirar_registros()
        paciente_normalizado = paciente.lower().strip()
        anteriores = len(self.registros)
        self.registros = [
            registro
            for registro in self.registros
            if registro.get("paciente") != paciente_normalizado
        ]
        eliminados = anteriores - len(self.registros)
        if eliminados:
            self._guardar()
        return eliminados

    def buscar_antecedentes(self, paciente: str, consulta: str = "") -> List[Dict[str, Any]]:
        self._expirar_registros()
        paciente_lower = paciente.lower().strip()
        terminos = [t for t in re.findall(r"[a-záéíóúñ0-9]+", consulta.lower()) if len(t) > 2]
        resultados = []
        for reg in self.registros:
            if reg["paciente"] == paciente_lower:
                if not terminos:
                    resultados.append(reg)
                else:
                    texto = f"{reg['clave']} {reg['valor']}".lower()
                    if any(t in texto for t in terminos):
                        resultados.append(reg)
        return resultados


class SistemaMemoriaClinica:
    # Unifica la memoria de corto plazo y largo plazo con persistencia
    def __init__(
        self,
        limite_giros: int = 10,
        ruta_largo_plazo: Optional[str] = None,
        retencion_dias: Optional[int] = None,
    ):
        self.corto_plazo = MemoriaCortoPlazo(limite_giros=limite_giros)
        self.largo_plazo = MemoriaLargoPlazo(
            ruta_archivo=ruta_largo_plazo,
            retencion_dias=retencion_dias,
        )

    def registrar_mensaje(self, rol: str, contenido: str):
        self.corto_plazo.agregar_interaccion(rol, contenido)

    def obtener_contexto_reciente(self) -> str:
        lineas = []
        for turno in self.corto_plazo.obtener_historial():
            lineas.append(f"{turno['rol']}: {turno['contenido']}")
        return "\n".join(lineas)

    def obtener_resumen_antecedentes(self, paciente: str) -> str:
        antecedentes = self.largo_plazo.buscar_antecedentes(paciente)
        if not antecedentes:
            return ""
        items = [f"{a['clave'].replace('_', ' ').capitalize()}: {a['valor']}" for a in antecedentes]
        return "Antecedentes y preferencias del paciente:\n" + "\n".join(f"- {item}" for item in items)

    def eliminar_antecedentes_paciente(self, paciente: str) -> int:
        return self.largo_plazo.eliminar_antecedentes_paciente(paciente)
