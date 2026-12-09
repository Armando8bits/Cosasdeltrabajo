# Cambios para bb-qa-core-ai

Archivos con la misma ruta relativa que el repo del trabajo. Copiarlos encima, revisar `git diff` y hacer el commit allí.

| Archivo | Cambio |
|---|---|
| `src/scripts/transformar_tc.py` (nuevo) | Pasos deterministas del transformador: `exec`, `clasificar`, `resultado`, `limpiar`, `codificacion`, `cierre` |
| `src/scripts/test_transformar_tc.py` (nuevo) | 18 pruebas herméticas (conexión simulada) |
| `src/scripts/validate_external_tc.py` | Acepta `No ejecutado — supuesto_controlado: <razón>` como resultado esperado |
| `.github/agents/transformador-plantilla-sp.agent.md` | Máximo 4 iteraciones; 5.3/5.4 invocan `transformar_tc.py`; reglas 3, 5, 10, 12, 14, 15 genéricas |

`parches/` trae los diffs contra el HEAD del repo del trabajo (el del agente incluye también cambios previos sin commit).

Pendiente de probar en el trabajo: `clasificar` asume columnas `numero` y `mensaje` en `cobis..cl_errores`, y `exec` contra SYBASE02.

Prueba: `cd src/scripts && python -X utf8 -m pytest test_transformar_tc.py`
