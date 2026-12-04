import json
import os

import pandas as pd
import streamlit as st


RUTA_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "data",
    "observabilidad",
    "ejecuciones.jsonl",
)

st.set_page_config(
    page_title="Observabilidad Clínica Vitalis",
    page_icon="",
    layout="wide",
)
st.title("Dashboard de Observabilidad - Clínica Vitalis")
st.caption(
    "Métricas y trazas resumidas. El registro no contiene consultas, prompts, "
    "respuestas ni nombres de pacientes."
)

if not os.path.exists(RUTA_LOG):
    st.warning("Todavía no existen registros. Ejecuta primero: python evaluar_observabilidad.py")
    st.stop()

registros = []
with open(RUTA_LOG, "r", encoding="utf-8") as archivo:
    for linea in archivo:
        try:
            registros.append(json.loads(linea))
        except json.JSONDecodeError:
            continue

if not registros:
    st.warning("El archivo de observabilidad está vacío.")
    st.stop()

df = pd.DataFrame(registros)
evaluaciones_todas = df[df.get("tipo", pd.Series(dtype=str)) == "evaluacion"].copy()
if evaluaciones_todas.empty:
    st.warning("No hay evaluaciones. Ejecuta python evaluar_observabilidad.py.")
    st.stop()

if "evaluacion_id" in evaluaciones_todas:
    lotes = evaluaciones_todas["evaluacion_id"].dropna()
    ultimo_lote = lotes.iloc[-1] if not lotes.empty else None
else:
    ultimo_lote = None

if ultimo_lote:
    filas_lote = df[df.get("evaluacion_id") == ultimo_lote].copy()
    trace_ids = set(filas_lote["trace_id"].dropna()) if "trace_id" in filas_lote else set()
    if "trace_id" in df:
        lote = df[
            (df.get("evaluacion_id") == ultimo_lote)
            | df["trace_id"].isin(trace_ids)
        ].copy()
    else:
        lote = filas_lote
    evaluaciones = lote[lote["tipo"] == "evaluacion"].copy()
else:
    lote = df.copy()
    evaluaciones = evaluaciones_todas

evaluaciones["correcto"] = evaluaciones["correcto"].fillna(False).astype(bool)
evaluaciones["escalado"] = evaluaciones.get(
    "escalado", pd.Series(False, index=evaluaciones.index)
).fillna(False).astype(bool)
precision = evaluaciones["correcto"].mean() * 100
latencias = pd.to_numeric(evaluaciones["latencia_ms"], errors="coerce").dropna()
latencia_media = latencias.mean() if not latencias.empty else 0
latencia_p95 = latencias.quantile(0.95) if not latencias.empty else 0
latencia_maxima = latencias.max() if not latencias.empty else 0
fallback_rate = (
    evaluaciones.get("llm_fallback", pd.Series(False, index=evaluaciones.index))
    .fillna(False)
    .astype(bool)
    .mean()
    * 100
)
escalado_rate = evaluaciones["escalado"].mean() * 100

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Precisión global", f"{precision:.1f}%")
c2.metric("Latencia media", f"{latencia_media:.2f} ms")
c3.metric("Latencia p95", f"{latencia_p95:.2f} ms")
c4.metric("Latencia máxima", f"{latencia_maxima:.2f} ms")
c5.metric("Escalado a humano", f"{escalado_rate:.1f}%")
st.metric("Ejecuciones con fallback LLM", f"{fallback_rate:.1f}%")

st.subheader("Precisión por grupo")
precision_grupo = (
    evaluaciones.groupby("grupo", dropna=False)["correcto"]
    .agg(["sum", "count", "mean"])
    .reset_index()
    .rename(
        columns={
            "sum": "correctos",
            "count": "escenarios",
            "mean": "precision",
        }
    )
)
precision_grupo["precision"] *= 100
st.dataframe(precision_grupo, use_container_width=True, hide_index=True)
if not precision_grupo.empty:
    st.bar_chart(precision_grupo.set_index("grupo")["precision"])

st.subheader("Escenarios")
columnas_evaluacion = [
    columna
    for columna in (
        "escenario",
        "grupo",
        "intencion_esperada",
        "intencion_obtenida",
        "correcto",
        "latencia_ms",
        "escalado",
        "llm_fallback",
    )
    if columna in evaluaciones.columns
]
st.dataframe(
    evaluaciones[columnas_evaluacion],
    use_container_width=True,
    hide_index=True,
)

st.subheader("Escenarios fallidos")
fallidos = evaluaciones[~evaluaciones["correcto"]]
if fallidos.empty:
    st.info("No hubo escenarios fallidos en esta evaluación.")
else:
    columnas_fallas = [
        columna
        for columna in (
            "escenario",
            "grupo",
            "intencion_esperada",
            "intencion_obtenida",
            "causa_probable",
            "latencia_ms",
        )
        if columna in fallidos.columns
    ]
    st.dataframe(
        fallidos[columnas_fallas],
        use_container_width=True,
        hide_index=True,
    )

st.subheader("Latencia media por paso")
pasos = lote[lote.get("tipo", pd.Series(dtype=str)) == "paso"].copy()
if pasos.empty:
    st.info("No hay trazas por paso para este lote.")
else:
    pasos["latencia_ms"] = pd.to_numeric(pasos["latencia_ms"], errors="coerce")
    pasos["paso"] = pasos["categoria"].astype(str) + " / " + pasos["nombre"].astype(str)
    pasos_agrupados = (
        pasos.groupby("paso", dropna=False)["latencia_ms"]
        .mean()
        .sort_values(ascending=False)
    )
    st.bar_chart(pasos_agrupados)

errores_paso = pasos[pasos.get("estado", pd.Series(dtype=str)) == "error"]
st.subheader("Errores en nodos, herramientas y LLM")
if errores_paso.empty:
    st.info("No se registraron pasos fallidos en este lote.")
else:
    st.dataframe(
        errores_paso[
            [
                columna
                for columna in (
                    "categoria",
                    "nombre",
                    "tipo_error",
                    "latencia_ms",
                    "trace_id",
                )
                if columna in errores_paso.columns
            ]
        ],
        use_container_width=True,
        hide_index=True,
    )
