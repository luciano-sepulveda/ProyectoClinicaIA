import os


def get_llm():
    proveedor = os.environ.get("LLM_PROVIDER", "simulado").strip().lower()
    if proveedor == "simulado":
        return None

    modelo = os.environ.get("MODELO_LLM", "gemini-1.5-flash")
    if proveedor == "gemini":
        api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        if not api_key:
            return None
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=modelo,
            google_api_key=api_key,
            temperature=0,
        )

    if proveedor == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=modelo, temperature=0)

    raise ValueError(f"LLM_PROVIDER no reconocido: {proveedor}")
