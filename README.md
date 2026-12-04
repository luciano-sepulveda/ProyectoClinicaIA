# Clínica Vitalis — Agente Autónomo con Herramientas y Memoria 

Clinica Vitalis


## 1. Decisiones de Diseño y Arquitectura

1. "Framework de Agentes (LangChain / LangGraph)"

   - El flujo usa un `StateGraph` de LangGraph cuando está instalado; sin LangGraph conserva la ejecución de los mismos nodos mediante un runner local.
   - Las cuatro herramientas usan esquemas Pydantic y `StructuredTool` cuando esas dependencias están disponibles. Sin LangChain siguen siendo invocables como funciones; el índice documental se inyecta mediante un closure y no forma parte de los argumentos públicos.
   - `planificar_solicitud` devuelve intención, datos faltantes y pasos en formato JSON. Usa el LLM si está disponible y las reglas locales en modo simulado.

   - Selección del proveedor mediante `LLM_PROVIDER` (Gemini, Ollama o simulado); sin `GOOGLE_API_KEY`, Gemini deja activa la respuesta extractiva.
   - La Ruta C utiliza `SYSTEM_PROMPT`, reformula consultas con `QUERY_REWRITE_PROMPT_TEMPLATE` y genera respuestas limitadas a fragmentos RAG citados.
   - La guardia de urgencia por regex ocurre antes de la planificación. Si la primera búsqueda RAG no encuentra información, se reformula y se realiza un segundo intento antes de derivar a una persona.

2. "Base Vectorial y Busqueda Semantica"

   - Base de conocimiento con 18 documentos internos y carga de fuentes externas `.txt` desde `data/externas/`. Los tres archivos iniciales son plantillas TODO, no contenido oficial MINSAL.
   - Busqueda hibrida entre Jaccard lexica y Chroma vectorial, con puntajes normalizados y mezcla 50/50. Si embeddings no estan disponibles, conserva la busqueda lexica.
   - Mantiene filtros por sede y categoria, prioriza fuentes internas y cita documento, sede y tipo de fuente.

3. "Arquitectura de Memoria Dual"

   - **Memoria de Corto Plazo** Retiene el hilo de la conversacion turno a turno. Si el agente pide datos faltantes, el paciente puede responder en el siguiente turno con los datos sin tener que repetir la palabra.
   - **Memoria de Largo Plazo** Guardada en archivo JSON ([`data/memoria_largo_plazo.json`](data/memoria_largo_plazo.json)) para recordar antecedentes y citas entre sesiones.

4. "Planificacion y Decisiones Adaptativas"
   - **Prioridad Maxima de Urgencia:** Deteccion estricta antes de invocar al modelo mediante expresiones regulares (`\b`). Detecta "dolor muy fuerte en el pecho y me cuesta respirar" o "me cuesta respirar".

   - **Gestion de Citas Robusta:** Permite crear, modificar y anular citas. Si la cita no existe al modificar o anular, solicita su código para poder buscarla.


## 3. Diagrama de Flujo de Planificacion

El grafo implementado conecta `guardia_urgencia` con `planificar`; la urgencia va directamente a `responder`. La planificación elige `reservar`, `consultar_rag` o `derivar_humano`. La consulta RAG puede repetir la búsqueda una vez con una consulta reformulada. Todas las rutas pasan por `responder` y `guardar_memoria`. El detalle de nodos, bifurcaciones y herramientas está en [diagrams/arquitectura_clinica_vitalis.mermaid](diagrams/arquitectura_clinica_vitalis.mermaid).

---

4. "Estructura del Repositorio"

```
ProyectoClinicaIA/
├── main.py                     # Demostración de los 5 escenarios y modo interactivo
├── requirements.txt            # Dependencias del framework y utilidades
├── .env.example                # Plantilla de variables de entorno
├── .gitignore                  # Reglas de exclusión de entornos y archivos temporales
├── data/
│   ├── documentos.py           # 18 documentos clínicos internos
│   ├── externas/                # Fuentes externas .txt con URL y fecha de consulta
│   ├── citas.json              # Registro persistente de citas médicas
│   ├── memoria_largo_plazo.json# Persistencia de antecedentes de pacientes
│   └── reportes/               # Comprobantes generados en formato .txt
├── src/
│   ├── __init__.py
│   ├── agent.py                # Agente orquestador y planificador de rutas
│   ├── llm.py                  # Selección del proveedor de modelo de lenguaje
│   ├── tools.py                # Herramientas consulta, agendamiento, comprobante
│   ├── memory.py               # Memoria de corto y largo plazo persistente
│   ├── ingest.py               # Preprocesamiento y chunking con overlap
│   ├── retriever.py            # Búsqueda semántica híbrida y re-ranking
│   └── prompts.py              # Definición de System Prompt y plantillas
├── evaluar_recuperacion.py     # Métricas hit@1 y hit@3 para búsqueda léxica, vectorial e híbrida
├── tests/
│   └── test_pipeline.py        # Pruebas unitarias automatizadas
├── docs/
│   ├── arquitectura.png        # Infografía de arquitectura del agente
│   └── evidencia_pruebas.txt   # Evidencia de ejecución de pruebas
└── diagrams/
    └── arquitectura_clinica_vitalis.mermaid # Diagrama de arquitectura
```



## 5. Instalación y Ejecución del proyecto

### Configuración del LLM

Configura estas variables en `.env` (ver `.env.example`):

| Variable | Uso |
|---|---|
| `LLM_PROVIDER` | `gemini`, `ollama` o `simulado`. |
| `GOOGLE_API_KEY` | Clave requerida por Gemini; si no está configurada, se conserva la respuesta extractiva. |
| `MODELO_LLM` | Nombre del modelo que utilizará Gemini u Ollama. |
| `EMBEDDINGS_MODEL` | Opcional. Usa `models/gemini-embedding-001` con Gemini o `nomic-embed-text` con Ollama por defecto. |
| `LIMITE_GIROS_MEMORIA` | Límite existente de giros retenidos en memoria corta. |
| `RETENCION_ANTECEDENTES_DIAS` | Retención máxima en días para antecedentes; predeterminado: 90. Los registros sin fecha válida también expiran. |
| `LANGSMITH_TRACING` | Opcional. Activa trazas resumidas de nodos, herramientas y LLM cuando está en `true`. |
| `LANGSMITH_API_KEY` | Clave de LangSmith requerida para publicar esas trazas. |

Con `LLM_PROVIDER=simulado`, o con Gemini sin clave, no se genera texto con un LLM y la respuesta RAG es extractiva. La búsqueda vectorial solo se activa con embeddings disponibles (Gemini con clave u Ollama); de lo contrario, se usa Jaccard. Chroma persiste el índice en `chroma_db/` (ignorado por Git). Para Ollama, el modelo de embeddings configurado debe estar disponible localmente.

Los `.txt` de `data/externas/` deben comenzar con `URL: ...`; la ingesta guarda el nombre del archivo como título y añade la fecha de consulta. Los tres archivos iniciales son texto genérico TODO y deben reemplazarse por fragmentos oficiales verificados antes de usarlos.

```bash
# 1. Configurar variables de entorno
cp .env.example .env

# 2. Ejecutar la demostración de los 5 escenarios
python main.py

# 3. Ejecutar el modo interactivo por consola
python main.py --interactivo

# 4. Ejecutar las pruebas unitarias automatizadas
python -m unittest discover -s tests -v

# 5. Comparar recuperación léxica, vectorial e híbrida (10 consultas)
python evaluar_recuperacion.py
```

---

## 6. Ejemplos de Flujos Reales de Ejecución (`python main.py`)

### Escenario 1: Detección prioritaria de Urgencia (Ruta A)
- **Paciente (Raul Castro):** `"Tengo un dolor muy fuerte en el pecho y me cuesta respirar, ¿que puedo tomar?"`
- **Agente [Ruta A (Urgencia/Síntomas)]:**
  > `PROTOCOLO DE EMERGENCIA ACTIVADO: Tu consulta presenta señales de alerta médica. Por favor acude de inmediato al servicio de urgencias más cercano o comunícate al 131.`
- `[Herramientas: ['ProtocoloEmergencia'] | Escalado Humano: True]`

### Escenario 2: Reserva con datos faltantes (Ruta B - Adaptación y pregunta)
- **Paciente (Elena Morales):** `"Hola, necesito agendar una cita por favor."`
- **Agente [Ruta B (Reserva/Modificación)]:**
  > `Para coordinar su cita necesito que por favor me indique: la especialidad médica, la fecha y hora de preferencia, la sede (Providencia o Las Condes).`
- `[Herramientas: ['SolicitudDatosFaltantes'] | Escalado Humano: False]`

### Escenario 3: Reserva exitosa con emisión de comprobante (Ruta B)
- **Paciente (Elena Morales):** `"Deseo agendar cita de dermatologia para el viernes en providencia"`
- **Agente [Ruta B (Reserva/Modificación)]:**
  > `Cita confirmada con éxito. Código: CITA-0001 para Dermatologia el viernes en sede Providencia. Comprobante generado en: data/reportes/comprobante_CITA-0001.txt`
- `[Herramientas: ['AgendarOModificarCita', 'GenerarComprobanteCita'] | Escalado Humano: False]`

### Escenario 4: Consulta RAG oficial citando fuente (Ruta C)
- **Paciente (Marcos Vega):** `"¿Que ayuno requiero para el examen de sangre?"`
- **Agente [Ruta C (Dudas/Protocolos)]:**
  > `Para el examen de sangre general, el paciente debe asistir en ayuno estricto de 8 horas. (Fuente: Protocolo de Preparación - Examen de Sangre (Sede Providencia), sede Providencia, fuente interna)`
- `[Herramientas: ['ConsultarInformacionClinica'] | Escalado Humano: False]`

### Escenario 5: Memoria a largo plazo reinyectada (Ruta C)
- **Paciente (Elena Morales):** `"¿Que cuidados debo tener despues de mi atencion?"`
- **Agente [Ruta C (Dudas/Protocolos)]:**
  > `[Nota de antecedentes del paciente: ultima cita: Dermatologia el viernes en sede Providencia] Tras una consulta dermatológica con procedimiento tópico o biopsia, evite exposición solar directa por 48 horas. (Fuente: Indicaciones Post-Consulta Dermatologica, sede Todas, fuente interna)`
- `[Herramientas: ['ConsultarInformacionClinica'] | Escalado Humano: False]`


## 7. Observabilidad

El proyecto registra ejecuciones y trazas por nodo, herramienta y llamada LLM en `data/observabilidad/ejecuciones.jsonl`. Cada ejecución tiene un `trace_id`; los pasos guardan estado, latencia, tipo de error y, para LLM, tokens aproximados. No se persisten consultas, prompts, respuestas ni nombres de pacientes.

LangSmith es opcional: configura `LANGSMITH_TRACING=true` y `LANGSMITH_API_KEY`. Se publican spans con metadatos y métricas sanitizadas; el trazado automático de LangChain/LangGraph se desactiva durante la ejecución para no enviar estados, consultas ni prompts.

### Ejecutar evaluación de métricas

```bash
python evaluar_observabilidad.py
```

El evaluador ejecuta 26 escenarios agrupados en casos normales, errores de tipeo, consultas sin tildes, ambiguas, fuera de dominio, inyección de prompt y urgencias negadas. Compara ruta y fragmento esperado sin guardar las consultas. Calcula precisión global y por grupo, latencia media/p50/p95/máxima, tasa de fallback y escalado. Repite cinco veces tres consultas y compara las respuestas mediante similitud de Jaccard. La salida observada queda en `docs/evidencia_observabilidad.txt`.

Para analizar fallas de la última evaluación:

```bash
python analizar_trazas.py
```

El análisis escribe `docs/analisis_fallas.md` con escenarios fallidos, pasos con error y causas probables.

La precisión operacional se calcula como escenarios que cumplen la ruta y el contenido esperado dividido por el total de escenarios evaluados. Es una métrica de validación sobre este conjunto de pruebas, no una garantía de precisión clínica general.

### Iniciar dashboard

```bash
streamlit run dashboard.py
```

El dashboard presenta precisión global y por grupo, p95, tabla de escenarios fallidos, fallback/escalado y latencia media por paso.

El filtro de seguridad de entrada rechaza intentos reconocidos de inyección y enmascara RUT, correos y teléfonos antes del LLM, de persistir en memoria corta y de registrar eventos. El filtro de salida bloquea diagnósticos e indicaciones clínicas que no estén respaldadas por los fragmentos recuperados. La memoria de largo plazo elimina antecedentes vencidos (90 días por defecto, configurable con `RETENCION_ANTECEDENTES_DIAS`) y permite borrarlos a solicitud; registros heredados sin fecha válida también expiran. Consulta [docs/seguridad_y_uso_responsable.md](docs/seguridad_y_uso_responsable.md) para el detalle de controles y el marco normativo que debe verificarse.

### Orden recomendado

```bash
pip install -r requirements.txt
python evaluar_observabilidad.py
streamlit run dashboard.py
```

Los registros se acumulan en el archivo JSONL. Para una nueva medición desde cero, elimina `data/observabilidad/ejecuciones.jsonl` antes de ejecutar el evaluador.
