# Análisis de fallas de observabilidad

- Lote evaluado: `e00082eb-ed2b-4770-9ada-a6a9dc377e3b`
- Escenarios: 26
- Escenarios fallidos: 6
- Errores registrados por paso: 0
- Fallbacks LLM registrados: 39

## Escenarios fallidos

| Escenario | Grupo | Ruta esperada | Ruta obtenida | Causa probable |
|---|---|---|---|---|
| consulta_ayuno | normales | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |
| typo_ayuno | errores_de_tipeo | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |
| typo_ecografia | errores_de_tipeo | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |
| fuera_banco | fuera_de_dominio | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |
| negacion_sangrado | urgencias_con_negacion | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |
| negacion_respiracion | urgencias_con_negacion | RUTA_C_CONSULTA | RUTA_C_CONSULTA | fragmento esperado ausente |

## Conteo por causa probable

| Causa probable | Casos |
|---|---:|
| fragmento esperado ausente | 6 |

## Errores por paso

| Categoría | Paso | Tipo de error | Latencia (ms) |
|---|---|---|---:|
| Ninguno | - | - | - |

El análisis usa únicamente metadatos de trazas y resultados booleanos; no incluye consultas, prompts, respuestas ni nombres de pacientes.
Las causas son heurísticas para orientar el diagnóstico y no sustituyen la revisión del paso registrado.
