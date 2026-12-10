# Cambios para bb-qa-core-ai

Archivos con la misma ruta relativa que el repo del trabajo. Copiarlos encima, revisar `git diff` y hacer el commit allí.

Resultado del merge de las tres versiones de `Downloads\cambios` (`Original`, `originales + _json_safe`, `otro intento`).

| Archivo | Cambio | Origen |
|---|---|---|
| `src/scripts/transformar_tc.py` (nuevo) | Pasos deterministas del transformador: `exec`, `clasificar`, `resultado`, `limpiar`, `codificacion`, `cierre`; `exec` con `_json_safe` | json_safe |
| `src/scripts/test_transformar_tc.py` (nuevo) | 18 pruebas herméticas (conexión simulada) | igual en todas |
| `src/scripts/validate_external_tc.py` | Acepta `No ejecutado — supuesto_controlado: <razón>`; carga `.env` y mapea `DB_*`→`SYBASE_*` (el import de `dotenv` es opcional); los subprocesos (parser y discovery) corren en UTF-8 para que no falle en Windows (cp1252) | combinado: mío + Original |
| `src/scripts/discover_data.py` | Adaptador JDBC `ConexionJdbc` (clase de módulo) cuando el wrapper tsql no sirve: **fija y verifica `--database`** con `setCatalog` + `db_name()` y falla cerrado si no coincide; corrige la ruta a `src/` para importar `config.coneccion` | Original + ajustes |
| `src/scripts/test_discover_data.py` (nuevo) | 12 pruebas herméticas del adaptador (base fijada, base distinta, errores, tipos) | nuevo |
| `.github/agents/agente-qa-auto-05-test-cases-normalizador.agent.md` | El discovery se ejecuta por defecto en cualquier SO; `--skip-discovery` solo como contingencia; credenciales: sin contraseñas en línea de comandos, mapeo `DB_*`→`SYBASE_*` solo en memoria | nuevo en este repo |
| `.github/agents/transformador-plantilla-sp.agent.md` | Máx. 4 iteraciones; 5.3/5.4 invocan `transformar_tc.py`; reglas genéricas; tarjeta roja con "Ajuste adicional" | actual + Original (tarjeta) |

No se incluyen: `validate_external_tc copy.py` (duplicado) ni el agente de `otro intento` (versión anterior al script; todo su contenido ya está en el agente actual).

`parches/` trae los diffs contra el HEAD del repo del trabajo (el del agente incluye también cambios previos sin commit).

Pendiente de probar en el trabajo: `clasificar` asume columnas `numero` y `mensaje` en `cobis..cl_errores`, y `exec` contra SYBASE02.

Prueba (desde el repo del trabajo, con todos los scripts): `cd src/scripts && python -X utf8 -m pytest test_transformar_tc.py`
