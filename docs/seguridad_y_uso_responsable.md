# Seguridad y uso responsable

Clínica Vitalis es un asistente informativo y administrativo. No entrega
diagnósticos ni reemplaza la evaluación de un profesional de salud. Ante una
urgencia, el aviso del modo interactivo indica llamar al 131.

## Controles implementados

| Riesgo | Control implementado (archivo y función) | Cómo se prueba |
|---|---|---|
| Inyección de prompt en la consulta | `src/seguridad.py`: `contiene_inyeccion_prompt`, `filtrar_entrada`; `src/agent.py`: nodo `filtrar_entrada` después de la guardia de urgencia y antes de planificar | `TestSecurity.test_filtro_entrada_detecta_patrones_y_registra_sin_consulta`; `TestAgent.test_inyeccion_se_bloquea_antes_de_planificar` |
| Exposición de datos personales en prompts, trazas o memoria corta | `src/seguridad.py`: `enmascarar_datos_personales`; aplicado en `src/agent.py`, `src/observability.py` y `invocar_llm` | `TestSecurity.test_enmascara_rut_correo_y_telefonos_chilenos`; `TestAgent.test_enmascara_datos_antes_de_guardar_en_memoria_corta`; `TestObservability.test_llm_recibe_texto_con_datos_personales_enmascarados`; `TestObservability.test_trace_id_y_filtro_de_datos_privados` |
| Diagnóstico o indicación clínica nueva en una respuesta | `src/seguridad.py`: `filtrar_salida`; `src/agent.py`: nodo `_nodo_responder`, con contexto de los fragmentos recuperados | `TestSecurity.test_filtro_salida_bloquea_diagnostico_e_indicacion_nueva`; `TestSecurity.test_filtro_salida_permite_indicacion_respaldada_por_fuente`; `TestAgent.test_responder_aplica_filtro_de_salida` |
| Conservación de antecedentes más allá del plazo configurado o solicitud de eliminación | `src/memory.py`: `MemoriaLargoPlazo._expirar_registros`, `eliminar_antecedentes_paciente`; `SistemaMemoriaClinica.eliminar_antecedentes_paciente` | `TestRetention.test_elimina_todos_los_antecedentes_de_un_paciente`; `TestRetention.test_expira_registros_antiguos_y_sin_fecha`; `TestRetention.test_retencion_se_configura_por_variable_de_entorno` |
| Confusión sobre el alcance del asistente | `main.py`: `ejecutar_modo_interactivo` muestra el aviso antes de solicitar el nombre | `TestSecurity.test_modo_interactivo_muestra_aviso_antes_de_pedir_nombre` |

La retención de antecedentes de largo plazo se configura con
`RETENCION_ANTECEDENTES_DIAS`; su valor predeterminado es 90 días. Al cargar la
memoria, se eliminan registros vencidos y registros heredados sin fecha de
creación o actualización válida. La eliminación por paciente persiste los
cambios en el archivo JSON. La memoria corta permanece en memoria durante la
sesión y está limitada por `LIMITE_GIROS_MEMORIA`.

El enmascaramiento se aplica antes de invocar el LLM y antes de registrar
eventos estructurados; los campos que contienen consultas, respuestas,
prompts, argumentos o nombres de pacientes se excluyen de las trazas JSONL.
LangSmith, cuando se activa, recibe metadatos sanitizados, no el contenido de
las conversaciones.

Estos controles son defensas de aplicación y no garantizan la detección de
todas las variantes de inyección, la eliminación de copias externas ni el
cumplimiento normativo por sí solos. Antes de usar el sistema con datos reales,
revise configuración, almacenamiento, respaldos, accesos y procedimientos de
retención/eliminación.

## Marco normativo a considerar

Considere, entre otras normas que correspondan, la Ley 19.628 sobre protección
de datos personales, la Ley 20.584 sobre derechos y deberes de las personas en
relación con acciones vinculadas a su atención en salud y la Ley 21.719. Debe
verificar el texto oficial vigente, su entrada en vigor y su aplicabilidad al
caso de uso antes de tomar decisiones de cumplimiento. Este documento no cita
artículos ni constituye asesoría legal.
