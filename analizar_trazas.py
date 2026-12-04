import json
import os


ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(ROOT_DIR, "data", "observabilidad", "ejecuciones.jsonl")
REPORT_FILE = os.path.join(ROOT_DIR, "docs", "analisis_fallas.md")


def cargar_registros(ruta=LOG_FILE):
    registros = []
    with open(ruta, "r", encoding="utf-8") as archivo:
        for numero_linea, linea in enumerate(archivo, start=1):
            try:
                registros.append(json.loads(linea))
            except json.JSONDecodeError as error:
                print(
                    f"Advertencia: línea JSONL inválida {numero_linea} "
                    f"({error.msg}); se omite."
                )
    return registros


def _ultimo_lote_evaluado(registros):
    evaluaciones = [
        registro
        for registro in registros
        if registro.get("tipo") == "evaluacion"
    ]
    lotes = [
        registro.get("evaluacion_id")
        for registro in evaluaciones
        if registro.get("evaluacion_id")
    ]
    if lotes:
        lote = lotes[-1]
        filas_lote = [
            registro
            for registro in evaluaciones
            if registro.get("evaluacion_id") == lote
        ]
        trace_ids = {
            registro.get("trace_id")
            for registro in filas_lote
            if registro.get("trace_id")
        }
        return [
            registro
            for registro in registros
            if registro.get("evaluacion_id") == lote
            or registro.get("trace_id") in trace_ids
        ]
    return registros


def _causa(escenario, pasos):
    tipos_error = [
        str(paso.get("tipo_error", "")).lower()
        for paso in pasos
        if paso.get("estado") == "error"
    ]
    if any("timeout" in tipo for tipo in tipos_error):
        return "timeout LLM"
    if pasos:
        errores = [
            paso
            for paso in pasos
            if paso.get("estado") == "error"
        ]
        if errores:
            paso = errores[0]
            return (
                f"error en {paso.get('categoria', 'paso')} "
                f"{paso.get('nombre', 'desconocido')} "
                f"({paso.get('tipo_error', 'error')})"
            )

    if not escenario.get("ruta_correcta", True):
        return "ruta equivocada"
    if not escenario.get("fuente_citada", True):
        return "fuente faltante"
    if not escenario.get("fragmento_correcto", True):
        return "fragmento esperado ausente"
    return escenario.get("causa_probable") or "resultado inesperado"


def generar_reporte(registros):
    lote = _ultimo_lote_evaluado(registros)
    evaluaciones = [
        registro
        for registro in lote
        if registro.get("tipo") == "evaluacion"
    ]
    if not evaluaciones:
        raise ValueError("No hay escenarios de evaluación en el JSONL.")

    pasos_por_traza = {}
    for registro in lote:
        if registro.get("tipo") == "paso" and registro.get("trace_id"):
            pasos_por_traza.setdefault(registro["trace_id"], []).append(registro)

    fallidos = []
    for evaluacion in evaluaciones:
        if evaluacion.get("correcto") is False:
            pasos = pasos_por_traza.get(evaluacion.get("trace_id"), [])
            fallidos.append((evaluacion, _causa(evaluacion, pasos)))

    conteo_causas = {}
    for _, causa in fallidos:
        conteo_causas[causa] = conteo_causas.get(causa, 0) + 1

    errores_paso = [
        registro
        for registro in lote
        if registro.get("tipo") == "paso" and registro.get("estado") == "error"
    ]
    fallbacks = [
        registro
        for registro in lote
        if registro.get("tipo") == "fallback_llm"
    ]

    lineas = [
        "# Análisis de fallas de observabilidad",
        "",
        f"- Lote evaluado: `{evaluaciones[-1].get('evaluacion_id', 'histórico')}`",
        f"- Escenarios: {len(evaluaciones)}",
        f"- Escenarios fallidos: {len(fallidos)}",
        f"- Errores registrados por paso: {len(errores_paso)}",
        f"- Fallbacks LLM registrados: {len(fallbacks)}",
        "",
        "## Escenarios fallidos",
        "",
        "| Escenario | Grupo | Ruta esperada | Ruta obtenida | Causa probable |",
        "|---|---|---|---|---|",
    ]
    if fallidos:
        for evaluacion, causa in fallidos:
            lineas.append(
                f"| {evaluacion.get('escenario', 'sin_id')} | "
                f"{evaluacion.get('grupo', 'sin_grupo')} | "
                f"{evaluacion.get('intencion_esperada', 'N/D')} | "
                f"{evaluacion.get('intencion_obtenida', 'N/D')} | {causa} |"
            )
    else:
        lineas.append("| Ninguno | - | - | - | - |")

    lineas.extend(
        [
            "",
            "## Conteo por causa probable",
            "",
            "| Causa probable | Casos |",
            "|---|---:|",
        ]
    )
    if conteo_causas:
        for causa, cantidad in sorted(
            conteo_causas.items(),
            key=lambda item: (-item[1], item[0]),
        ):
            lineas.append(f"| {causa} | {cantidad} |")
    else:
        lineas.append("| Sin fallas | 0 |")

    lineas.extend(
        [
            "",
            "## Errores por paso",
            "",
            "| Categoría | Paso | Tipo de error | Latencia (ms) |",
            "|---|---|---|---:|",
        ]
    )
    if errores_paso:
        for paso in errores_paso:
            lineas.append(
                f"| {paso.get('categoria', 'N/D')} | "
                f"{paso.get('nombre', 'N/D')} | "
                f"{paso.get('tipo_error', 'N/D')} | "
                f"{paso.get('latencia_ms', 0)} |"
            )
    else:
        lineas.append("| Ninguno | - | - | - |")

    lineas.extend(
        [
            "",
            "El análisis usa únicamente metadatos de trazas y resultados booleanos; "
            "no incluye consultas, prompts, respuestas ni nombres de pacientes.",
            "Las causas son heurísticas para orientar el diagnóstico y no sustituyen "
            "la revisión del paso registrado.",
        ]
    )
    return "\n".join(lineas) + "\n"


def analizar_trazas():
    if not os.path.exists(LOG_FILE):
        raise FileNotFoundError(
            f"No existe el registro {os.path.relpath(LOG_FILE)}. "
            "Ejecuta primero evaluar_observabilidad.py."
        )
    reporte = generar_reporte(cargar_registros())
    os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as archivo:
        archivo.write(reporte)
    print(reporte)
    print(f"Análisis guardado en: {os.path.relpath(REPORT_FILE)}")
    return reporte


if __name__ == "__main__":
    analizar_trazas()
