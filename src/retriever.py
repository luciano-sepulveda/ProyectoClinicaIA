import hashlib
import json
import logging
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_COLECCIONES: Dict[Tuple[str, str], Any] = {}
_HUELLAS_INDEXADAS: Dict[Tuple[str, str], str] = {}

STOPWORDS = {
    "el", "la", "los", "las", "un", "una", "de", "del", "en", "y", "o",
    "que", "se", "su", "sus", "por", "para", "con", "es", "esta", "esto",
    "sobre", "mi", "me", "yo", "quiero", "saber", "puedo", "tengo",
    "necesito", "hago", "hacer", "despues", "despues", "hay",
}

# Lematizacion o expansion de terminos comunes
EQUIVALENCIAS = {
    "horario": "horarios",
    "horarios": "horario",
    "atencion": "atiende",
    "atencion": "atiende",
    "atiende": "atencion",
}


def _normalizar(texto: str) -> str:
    # Quita tildes y caracteres diacriticos
    return "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )


def _tokenizar(texto: str) -> set:
    texto_norm = _normalizar(texto.lower())
    palabras = re.findall(r"[a-z0-9]+", texto_norm)
    tokens = {p for p in palabras if p not in STOPWORDS}
    tokens_expandidos = set(tokens)
    for t in tokens:
        if t in EQUIVALENCIAS:
            tokens_expandidos.add(EQUIVALENCIAS[t])
        # Manejo de plural/singular simple
        if t.endswith("s") and len(t) > 3:
            tokens_expandidos.add(t[:-1])
        else:
            tokens_expandidos.add(t + "s")
    return tokens_expandidos


def _similitud_jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    interseccion = len(a & b)
    union = len(a | b)
    return interseccion / union if union else 0.0


def buscar(
    indice: List[Dict],
    consulta: str,
    sede_filtro: Optional[str] = None,
    categoria_filtro: Optional[str] = None,
    top_k: int = 4,
) -> List[Dict]:
    # Busca chunks relevantes con similitud lexica Jaccard.
    tokens_consulta = _tokenizar(consulta)

    candidatos = _filtrar_candidatos(indice, sede_filtro, categoria_filtro)
    resultados = []
    for chunk in candidatos:
        # Busca en titulo, texto y categoria para capturar contexto completo
        texto_busqueda = f"{chunk.get('titulo', '')} {chunk.get('texto', '')} {chunk.get('categoria', '')}"
        tokens_doc = _tokenizar(texto_busqueda)
        score = _similitud_jaccard(tokens_consulta, tokens_doc)
        if score > 0:
            resultados.append({**chunk, "score": score})

    resultados.sort(key=lambda x: x["score"], reverse=True)
    return resultados[:top_k]


def buscar_lexica(
    indice: List[Dict],
    consulta: str,
    sede_filtro: Optional[str] = None,
    categoria_filtro: Optional[str] = None,
    top_k: int = 4,
) -> List[Dict]:
    return buscar(indice, consulta, sede_filtro, categoria_filtro, top_k)


def buscar_vectorial(
    indice: List[Dict],
    consulta: str,
    sede_filtro: Optional[str] = None,
    categoria_filtro: Optional[str] = None,
    top_k: int = 4,
    ruta_db: Optional[str] = None,
) -> Optional[List[Dict]]:
    candidatos = _filtrar_candidatos(indice, sede_filtro, categoria_filtro)
    if not candidatos or top_k <= 0:
        return []

    try:
        embeddings, proveedor, modelo = _crear_embeddings()
        if embeddings is None:
            return None

        import chromadb

        directorio = ruta_db or os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "chroma_db")
        )
        os.makedirs(directorio, exist_ok=True)
        nombre_coleccion = "clinica-vitalis-" + hashlib.sha256(
            f"{proveedor}:{modelo}".encode("utf-8")
        ).hexdigest()[:12]
        clave_cache = (directorio, nombre_coleccion)

        collection = _COLECCIONES.get(clave_cache)
        if collection is None:
            client = chromadb.PersistentClient(path=directorio)
            collection = client.get_or_create_collection(
                name=nombre_coleccion,
                metadata={"hnsw:space": "cosine"},
            )
            _COLECCIONES[clave_cache] = collection

        huella = _huella_indice(indice)
        metadata_coleccion = collection.metadata or {}
        huella_almacenada = metadata_coleccion.get("index_fingerprint")
        huella_almacenada = huella_almacenada or _HUELLAS_INDEXADAS.get(clave_cache)
        if huella_almacenada != huella:
            documentos = [chunk.get("texto", "") for chunk in indice]
            vectores = embeddings.embed_documents(documentos)
            ids = [str(chunk["chunk_id"]) for chunk in indice]
            metadatos = [_metadatos_chroma(chunk) for chunk in indice]

            existentes = collection.get(include=["metadatas"])["ids"]
            obsoletos = sorted(set(existentes) - set(ids))
            if obsoletos:
                collection.delete(ids=obsoletos)
            collection.upsert(
                ids=ids,
                documents=documentos,
                metadatas=metadatos,
                embeddings=vectores,
            )
            collection.modify(
                metadata={**metadata_coleccion, "index_fingerprint": huella}
            )
            _HUELLAS_INDEXADAS[clave_cache] = huella

        consulta_vector = embeddings.embed_query(consulta)
        filtros = _filtros_chroma(sede_filtro, categoria_filtro)
        resultados = collection.query(
            query_embeddings=[consulta_vector],
            n_results=min(len(candidatos), top_k),
            where=filtros,
            include=["metadatas", "documents", "distances"],
        )
        ids_resultado = resultados.get("ids", [[]])[0]
        metadatos_resultado = resultados.get("metadatas", [[]])[0]
        documentos_resultado = resultados.get("documents", [[]])[0]
        distancias = resultados.get("distances", [[]])[0]

        resultados_vectoriales = []
        for identificador, metadata, texto, distancia in zip(
            ids_resultado, metadatos_resultado, documentos_resultado, distancias
        ):
            similitud = max(0.0, min(1.0, 1.0 - float(distancia) / 2.0))
            resultados_vectoriales.append(
                {
                    **metadata,
                    "chunk_id": identificador,
                    "texto": texto,
                    "score": similitud,
                }
            )
        return resultados_vectoriales
    except ImportError as error:
        logger.warning("Búsqueda vectorial no disponible; se usa la léxica: %s", error)
        return None
    except Exception:
        logger.exception("Falló la búsqueda vectorial; se usa la búsqueda léxica")
        return None


def buscar_hibrida(
    indice: List[Dict],
    consulta: str,
    sede_filtro: Optional[str] = None,
    categoria_filtro: Optional[str] = None,
    top_k: int = 4,
    ruta_db: Optional[str] = None,
) -> List[Dict]:
    resultados_lexicos = buscar(
        indice, consulta, sede_filtro, categoria_filtro, top_k
    )
    resultados_vectoriales = buscar_vectorial(
        indice, consulta, sede_filtro, categoria_filtro, top_k, ruta_db
    )
    if resultados_vectoriales is None or not resultados_vectoriales:
        return resultados_lexicos

    max_lexico = max(
        (resultado["score"] for resultado in resultados_lexicos), default=0.0
    )
    scores_lexicos = {
        resultado["chunk_id"]: (
            resultado["score"] / max_lexico if max_lexico else 0.0
        )
        for resultado in resultados_lexicos
    }
    scores_vectoriales = {
        resultado["chunk_id"]: resultado["score"]
        for resultado in resultados_vectoriales
    }
    fragmentos = {
        resultado["chunk_id"]: resultado
        for resultado in resultados_lexicos + resultados_vectoriales
    }

    combinados = []
    for identificador, fragmento in fragmentos.items():
        score_lexico = scores_lexicos.get(identificador, 0.0)
        score_vectorial = scores_vectoriales.get(identificador, 0.0)
        combinados.append(
            {
                **fragmento,
                "score_lexico": score_lexico,
                "score_vectorial": score_vectorial,
                "score": (score_lexico + score_vectorial) / 2,
            }
        )
    combinados.sort(key=lambda resultado: resultado["score"], reverse=True)
    return combinados[:top_k]


def formatear_cita(chunk: Dict) -> str:
    titulo = chunk.get("titulo", "Documento oficial")
    sede = chunk.get("sede", "No especificada")
    tipo = chunk.get("tipo", "desconocida")
    return f"(Fuente: {titulo}, sede {sede}, fuente {tipo})"


def re_rankear(chunks: List[Dict]) -> List[Dict]:
    # Prioriza documentos de fuentes internas sobre externas
    return sorted(
        chunks,
        key=lambda c: (c.get("tipo") != "interna", -c.get("score", 0)),
    )


def _filtrar_candidatos(
    indice: List[Dict],
    sede_filtro: Optional[str],
    categoria_filtro: Optional[str],
) -> List[Dict]:
    candidatos = indice
    if sede_filtro:
        candidatos = [
            chunk for chunk in candidatos
            if chunk.get("sede") in (sede_filtro, "Todas", "Externa")
        ]
    if categoria_filtro:
        candidatos = [
            chunk for chunk in candidatos
            if chunk.get("categoria") == categoria_filtro
        ]
    return candidatos


def _crear_embeddings():
    proveedor = os.environ.get("LLM_PROVIDER", "simulado").strip().lower()
    if proveedor not in ("gemini", "ollama"):
        if proveedor != "simulado":
            logger.warning(
                "Proveedor de embeddings no reconocido (%s); se usa la búsqueda léxica",
                proveedor,
            )
        return None, proveedor, ""

    modelo_default = (
        "models/gemini-embedding-001" if proveedor == "gemini" else "nomic-embed-text"
    )
    modelo = os.environ.get("EMBEDDINGS_MODEL", "").strip() or modelo_default
    if proveedor == "gemini":
        api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        if not api_key:
            return None, proveedor, modelo
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return (
            GoogleGenerativeAIEmbeddings(model=modelo, google_api_key=api_key),
            proveedor,
            modelo,
        )

    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(model=modelo), proveedor, modelo


def _huella_indice(indice: List[Dict]) -> str:
    contenido = json.dumps(indice, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(contenido.encode("utf-8")).hexdigest()


def _metadatos_chroma(chunk: Dict) -> Dict[str, Any]:
    return {
        clave: valor
        for clave, valor in chunk.items()
        if clave not in ("texto", "score")
        and isinstance(valor, (str, int, float, bool))
    }


def _filtros_chroma(
    sede_filtro: Optional[str],
    categoria_filtro: Optional[str],
) -> Optional[Dict]:
    condiciones = []
    if sede_filtro:
        condiciones.append(
            {"sede": {"$in": [sede_filtro, "Todas", "Externa"]}}
        )
    if categoria_filtro:
        condiciones.append({"categoria": categoria_filtro})
    if not condiciones:
        return None
    if len(condiciones) == 1:
        return condiciones[0]
    return {"$and": condiciones}
