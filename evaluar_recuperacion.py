import os
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from data.documentos import DOCUMENTOS
from src.agent import cargar_entorno
from src.ingest import cargar_documentos_externos, construir_indice
from src.retriever import buscar_hibrida, buscar_lexica, buscar_vectorial


CONSULTAS = [
    {"pregunta": "¿Cuántas horas de ayuno requiere el examen de sangre en Providencia?", "doc_id": "doc_001"},
    {"pregunta": "Examen de sangre en Las Condes: ayuno y horario", "doc_id": "doc_002"},
    {"pregunta": "Cuidados de la piel tras biopsia dermatológica", "doc_id": "doc_003"},
    {"pregunta": "¿Qué porcentaje cubre Consalud en consultas?", "doc_id": "doc_004"},
    {"pregunta": "Preparación para ecografía abdominal y ayuno", "doc_id": "doc_006"},
    {"pregunta": "¿Qué debo hacer antes de una ecografía pélvica?", "doc_id": "doc_007"},
    {"pregunta": "Cobertura de Banmédica y Vida Tres en imágenes", "doc_id": "doc_008"},
    {"pregunta": "Atención Fonasa libre elección y bono", "doc_id": "doc_009"},
    {"pregunta": "Indicaciones después de extracción dental", "doc_id": "doc_010"},
    {"pregunta": "Preparación y dieta antes de colonoscopia", "doc_id": "doc_012"},
]


def _hit_rate(
    resultados: List[List[Dict]],
    k: int,
    total_consultas: int,
) -> float:
    aciertos = sum(
        1
        for consulta, lista in zip(CONSULTAS, resultados)
        if any(resultado.get("doc_id") == consulta["doc_id"] for resultado in lista[:k])
    )
    return aciertos / total_consultas if total_consultas else 0.0


def _formatear_metricas(resultados: Optional[List[List[Dict]]]) -> str:
    if resultados is None:
        return "N/D"
    total = len(CONSULTAS)
    return (
        f"{_hit_rate(resultados, 1, total):.0%} / "
        f"{_hit_rate(resultados, 3, total):.0%}"
    )


def evaluar_recuperacion() -> None:
    cargar_entorno()
    indice = construir_indice(DOCUMENTOS + cargar_documentos_externos())
    resultados_lexicos = []
    resultados_vectoriales = []
    resultados_hibridos = []
    vectorial_disponible = True

    for escenario in CONSULTAS:
        pregunta = escenario["pregunta"]
        resultados_lexicos.append(buscar_lexica(indice, pregunta, top_k=3))
        vectoriales = buscar_vectorial(indice, pregunta, top_k=3)
        if vectoriales is None:
            vectorial_disponible = False
            resultados_vectoriales.append([])
        else:
            resultados_vectoriales.append(vectoriales)
        resultados_hibridos.append(buscar_hibrida(indice, pregunta, top_k=3))

    print("\nEvaluación de recuperación (hit@1 / hit@3)")
    print(f"{'Estrategia':<20} {'hit@1 / hit@3':>16}")
    print("-" * 38)
    print(f"{'Léxica (Jaccard)':<20} {_formatear_metricas(resultados_lexicos):>16}")
    vector_resultado = (
        _formatear_metricas(resultados_vectoriales)
        if vectorial_disponible
        else "N/D (sin embeddings)"
    )
    print(f"{'Vectorial (Chroma)':<20} {vector_resultado:>16}")
    print(f"{'Híbrida':<20} {_formatear_metricas(resultados_hibridos):>16}")
    print(f"Consultas evaluadas: {len(CONSULTAS)}")


if __name__ == "__main__":
    evaluar_recuperacion()
