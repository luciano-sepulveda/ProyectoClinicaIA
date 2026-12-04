import os
import re
from datetime import date
from typing import List, Dict, Optional


def chunk_text(texto: str, chunk_size: int = 50, overlap: int = 15) -> List[str]:
    # Divide texto respetando limites de palabras y overlap
    palabras = texto.split()
    if len(palabras) <= chunk_size:
        return [texto]

    chunks = []
    inicio = 0
    while inicio < len(palabras):
        fin = inicio + chunk_size
        chunk = " ".join(palabras[inicio:fin])
        chunks.append(chunk)
        if fin >= len(palabras):
            break
        inicio = fin - overlap
    return chunks


def construir_indice(documentos: List[Dict]) -> List[Dict]:
    # Convierte documentos en chunks indexables con metadata completa
    indice = []
    for doc in documentos:
        chunks = chunk_text(doc["texto"])
        for i, chunk in enumerate(chunks):
            elemento = {
                "chunk_id": f"{doc['id']}_chunk{i}",
                "doc_id": doc["id"],
                "titulo": doc["titulo"],
                "sede": doc["sede"],
                "tipo": doc["tipo"],
                "categoria": doc["categoria"],
                "texto": chunk,
            }
            for campo in ("url_fuente", "fecha_consulta"):
                if campo in doc:
                    elemento[campo] = doc[campo]
            indice.append(elemento)
    return indice


def cargar_documentos_externos(ruta_directorio: Optional[str] = None) -> List[Dict]:
    directorio = ruta_directorio or os.path.join(
        os.path.dirname(__file__), "..", "data", "externas"
    )
    if not os.path.isdir(directorio):
        return []

    documentos = []
    for nombre_archivo in sorted(os.listdir(directorio)):
        if not nombre_archivo.lower().endswith(".txt"):
            continue

        ruta_archivo = os.path.join(directorio, nombre_archivo)
        if not os.path.isfile(ruta_archivo):
            continue
        with open(ruta_archivo, "r", encoding="utf-8-sig") as archivo:
            lineas = archivo.read().splitlines()
        encabezado = lineas[0].strip() if lineas else ""
        if not encabezado.startswith("URL:"):
            raise ValueError(
                f"El archivo externo debe comenzar con 'URL:': {ruta_archivo}"
            )

        url_fuente = encabezado[len("URL:"):].strip()
        if not url_fuente:
            raise ValueError(f"Falta la URL de la fuente en: {ruta_archivo}")

        nombre = os.path.splitext(nombre_archivo)[0]
        documentos.append(
            {
                "id": f"externa_{nombre}",
                "titulo": nombre.replace("_", " ").replace("-", " ").title(),
                "sede": "Externa",
                "tipo": "externa",
                "categoria": "general",
                "url_fuente": url_fuente,
                "fecha_consulta": date.today().isoformat(),
                "texto": "\n".join(lineas[1:]).strip(),
            }
        )
    return documentos
