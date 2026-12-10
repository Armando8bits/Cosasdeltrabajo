# Informe de actualizaciones — integración del agente 04 con `main`

Fecha: 2026-12-10. Base: `main` del repositorio del trabajo (`6c17491`). Rama de este repo: `integracion-agente4-C`.
Alcance: solo archivos; no se hizo commit ni push en el repositorio del trabajo.

## 1. Por qué se hizo

La corrida del 2026-12-09 en el trabajo (chat `chat12-9-26.json`) terminó en estado BLOQUEADO. Causas verificadas contra el zip del proyecto (rama `feature/ai-roque`) y `main`:

1. **Tres versiones del agente 4.**
   - A: `transformador-plantilla-sp.agent.md` en `main` (459 líneas, v1.0): prevalida ejecutando con un `_exec_*.py` y reemplaza el esperado por lo capturado.
   - B: nuestra edición de A (bucle de supuestos, `transformar_tc.py`).
   - C: `agente-qa-auto-04-transformador-plantilla-sp.agent.md` (UTF-16, solo en `feature/ai-roque`), la versión "actual" según `.github/docs/comparativo-agentes-01-04-v1.0.md`: QA_MANUAL, el esperado se preserva.
2. **El archivo de C estaba desactualizado.** Su Paso 2 ejecutaba `generate_dml_sybase.py --execute`, que `main` deshabilita (`EXECUTE_ENABLED = False`, decisión P7). Por eso la corrida falló con `EXECUTE_DESHABILITADO`.
3. **El flujo real de C ya existe y es seguro.** `src/scripts/correr_agente_04.py` encadena árbol de hijos, mapa/perfil, documento, plantilla del banco, validación, `ejecutar_casos_qa.py` (solo `SYBASE02`) y la tarjeta de cierre. Ya hace por script lo que se pidió: respaldo `SELECT INTO` y su control (`chk_respaldo_*`), controles `chk_*`, restitución por diferencias con verificación final, `BEGIN TRAN qa_guarda` con ROLLBACK, y se detiene si la base no queda restituida.
4. **El log del trabajo** (`corrida_agente_04_sp_registra_orden.log`) muestra que `correr_agente_04.py` falló en el paso 1: "Faltan variables de conexión en .env. Requeridas: DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD". Es un requisito de entorno aparte.

## 2. Decisiones

| Decisión | Resultado |
|---|---|
| Agente 4 oficial | C (se conserva el nombre de archivo, que ya usan `test_resolver_entrada.py` y la documentación) |
| P7 | No se toca `EXECUTE_ENABLED`; el agente deja de usar `--execute`, por lo que P7 ya no lo bloquea |
| Reverso y verificación | No se escribe un script nuevo: los hace el flujo de C (respaldo, controles, restitución) |
| Piezas de nuestra versión (B) que se portan | `clasificar` con `cobis..cl_errores`, bucle de supuestos con `Ajuste:`, `-- Espera:` y `pre`, y los cambios de 05, 06 y validador |
| `transformador-plantilla-sp.agent.md` (A) | Se elimina de la rama |
| H-63 (agente 02) | **No se aplica**: es política de proyecto. El agente 04 no crea filas de preparación nuevas hasta que se confirme |
| Mapeo `DB_*` → `SYBASE_*` | Se conserva. `qa-automatizacion/modules/env_bootstrap.py` solo resuelve el intérprete y revisa `qa-automatizacion/config/.env`; no carga las variables `SYBASE_*` |

## 3. Cambios por archivo

### `.github/agents/agente-qa-auto-04-transformador-plantilla-sp.agent.md` (reescrito, UTF-8, 127 líneas)
- Paso 2: `correr_agente_04.py --consolidado ... --sp ...` en lugar de `generate_dml_sybase.py --execute`.
- Paso 4: revisión de la intención de los PRE con `transformar_tc.py pre`.
- Paso 5: bucle de hasta 4 iteraciones (datos del grafo y del `perfil-json`, `pre`, `clasificar`, reejecución con `--casos`, línea `Ajuste:`), sin crear fixtures mientras H-63 siga vigente.
- Paso 6: `codificacion` y `cierre`.
- Reporte: la tarjeta de `cierre_agente_04.py` se copia literal.
- Paso 7 (cierre): estado general (`COMPLETADO`, `COMPLETADO_CON_AJUSTES`, `BLOQUEADO`), ruta y SHA-256, resumen de ejecución, cierre del bucle con las tres viñetas H-110 (Resueltos / Supuestos mantenidos / Ajuste adicional), confirmación de limpieza y, al final, la tarjeta de `cierre_agente_04.py` copiada literal.
- Secciones **Manejo de errores** y **Validaciones de cierre** (7 puntos), adaptadas de la versión v1.0.
- PROHIBIDO: `--execute`, otro servidor distinto de `SYBASE02`, `transformar_tc.py exec`, `pre --ejecutar-dml`, reescribir el esperado, dejar `RETURN @w_return`, pasar contraseñas por la línea de comandos.
- `argument-hint` con el formato `Obligatorios: insumo_consolidado=... archivo_sp=...` que exige `test_resolver_entrada.py`.

### Fusión con `transformador-plantilla-sp.agent.md` (v1.0 + nuestra edición): qué se llevó y qué no

| Contenido de la versión anterior | Destino |
|---|---|
| Reglas 10, 12, 14, 15, 16, 17 (EXEC completo sin `NULL OUTPUT`, sin temporales, UTF-8, `Ajuste:`, `-- Espera:`, nunca `RETURN @w_return`) | Llevadas: pasos 4 a 6, PROHIBIDO y validaciones de cierre |
| Regla 11 (credenciales) | Llevada a PROHIBIDO |
| Regla 13 (fecha del diagnóstico) | No hace falta: el documento de C ya trae `**Fecha:**` |
| Reglas 3, 4, 5, 6 (orden del POST, PRE con valores literales, línea base `MAX(tm_hora)`, comentario de POST de error) | **No aplican**: en C el PRE/POST los genera `qa_manual_caso.py` con respaldo `SELECT INTO`, controles `chk_*` y restitución por diferencias, no con consultas de línea base |
| Reglas 1, 2 y "Exclusiones" (sin `## CONFIG` ni `## DICCIONARIO SP-REST`) | **No aplican** en este agente: `validate_external_tc.py` (agente 05) agrega CONFIG, DICCIONARIO y EJECUCION POR GRUPOS como scaffolding de la plantilla del banco |
| Fases 1 a 4 (parseo del consolidado, diagnóstico de BD, mapeo de cuentas, generación del documento) | Sustituidas por `correr_agente_04.py` (árbol de hijos, mapa/perfil, `generate_dml_sybase.py`, validadores) |
| Fase 5.2 (`_exec_*.py` con jaydebeapi) y "NO EJECUTAR — anotar pendiente" | Descartadas: la ejecución es la de `ejecutar_casos_qa.py` |
| Manejo de errores | Llevado, adaptado |
| Validaciones de cierre 1 a 7 | Llevadas, adaptadas al validador de C |
| Salida esperada al usuario | Llevada (paso 7) |
| Tarjeta roja H-110 (formato "Resueltos / Supuestos mantenidos / Ajuste adicional") | Se conserva el contenido como viñetas del cierre del bucle y la tarjeta literal de C va al final. **Decisión por confirmar:** si prefieres un solo bloque con el formato H-110 exacto como tarjeta, hay que añadirlo al script `cierre_agente_04.py` (el agente no debe reescribir la tarjeta) |

Las reglas de formato marcadas "no aplican" se descartaron por reemplazo del mecanismo, no por olvido; se comprobó que la lógica equivalente vive en `qa_manual_caso.py`, `validate_external_tc.py` y `ejecutar_casos_qa.py`, pero no se comparó cada regla contra el código línea por línea.

### `src/scripts/transformar_tc.py` (nuevo, 670 líneas; subcomandos `exec`, `clasificar`, `pre`, `resultado`, `limpiar`, `codificacion`, `cierre`)
Ajustes hechos para convivir con el formato de C:
- **`resultado`** ahora escribe por defecto en `**Observado (agente 04):**`, justo bajo `**Resultado esperado:**`, y no toca el esperado. `--reemplazar-esperado` queda solo para documentos v1.0. Repetirlo actualiza la misma línea.
- **`resumen` / `cierre`** cuentan lo observado cuando existe; si no, el esperado.
- **`pre`** entiende el PRE del agente 04 (`-- PASO: VERIFICACION / ORIGINAL / PREPARACION / TRANSACCION`): evalúa solo las lecturas de `VERIFICACION` y `ORIGINAL` (SELECT sin `INTO`) e ignora respaldo, transacción y preparación. La intención se deduce de **Tablas afectadas:**: INSERT → la fila no debe existir (`vacio`); UPDATE, DELETE y SELECT → debe existir (`filas`). Sin esto, `pre` devolvía `NO_VERIFICABLE` en el 100 % de los casos del documento real.
- **`avisos_espera`** no avisa en ese formato (antes daba 51 advertencias que no aplicaban).
- Estados de `pre`: `OK`, `VACIO_ACCIDENTAL`, `CON_FILAS_INESPERADAS`, `SIN_ANOTACION`, `NO_VERIFICABLE`, `NO_EJECUTADO_DML`, `ERROR_SQL`.
- Corrección de un defecto hallado por un test de borde: un PRE sin lecturas devolvía cadena vacía y el `or` volvía al PRE original (conectaba a la base sin necesidad). Ahora devuelve `NO_VERIFICABLE` sin conectar.

### `src/scripts/discover_data.py` y `src/scripts/test_discover_data.py`
`ConexionJdbc` (conexión JDBC con `setCatalog` y verificación `db_name()`, fail-closed si no coincide con `--database`) y `SybaseTsqlConnection = ConexionJdbc` en el fallback de Windows.

### `src/scripts/validate_external_tc.py` y `src/scripts/test_validate_external_tc.py`
- Etiqueta `No ejecutado — supuesto_controlado: <razón>` aceptada por el validador.
- `python-dotenv` opcional y mapeo `DB_*` → `SYBASE_*` dentro del proceso.
- Subprocesos en UTF-8 (`PYTHONUTF8=1`, `encoding='utf-8'`, `errors='replace'`) para Windows.
- `-- Espera: vacio` se reconoce como `no_data` (`espera_vacio`).

### `.github/agents/agente-qa-auto-05-test-cases-normalizador.agent.md`
El discovery se usa por defecto en cualquier sistema operativo; `--skip-discovery` queda como contingencia y se reporta como `DISCOVERY: OMITIDO (<motivo exacto>)`. Se reescribió la frase de credenciales.

### `.github/agents/agente-qa-auto-06-test-cases-validator.agent.md`
V-DISCOVERY-01, punto 3: `espera_vacio` se trata como no aplicable.

### Eliminado
`.github/agents/transformador-plantilla-sp.agent.md` (A) y su parche.

## 4. Pruebas

Se ejecutaron en una copia del zip (sin base de datos; Python local).

- **Suite completa de `src/scripts`: 584 pasaron.** Incluye `test_resolver_entrada.py` (el agente 4 apunta ahora a un archivo que existe), `test_correr_agente_04.py`, `test_cierre_agente_04.py`, `test_ejecutar_casos_qa.py`, los de `transformar_tc.py`, `discover_data.py` y `validate_external_tc.py`.
- **Simulación con datos del chat** sobre el documento real de `sp_registra_orden` (51 casos, entregable de la corrida bloqueada). Valores: empresa 8974, producto 6, servicio `DEPREMO`, establecimiento `00001`, orden 10285455; tablas `bs_orden_deposito_sat` (INSERT, 940001/940002/940003), `bs_total_procesado`, `bs_orden`, `ba_establecimiento`, `bs_detalle`.
  - Base sin la fila a insertar: INSERT `OK`; lecturas que deben traer datos y vienen vacías → `VACIO_ACCIDENTAL` (TC01, TC02, TC04).
  - La fila 940001 ya existe: INSERT → `CON_FILAS_INESPERADAS` (TC01); TC04 → `OK`.
  - Todo vacío: todas las lecturas que esperan filas → `VACIO_ACCIDENTAL`.
- **Validador del banco con la línea `Observado`:** se aplicó `resultado` a TC01, TC02 y TC05 del documento real; `validate_qa_manual.py` dio exactamente el mismo resultado que antes (0 errores, 975 advertencias que ya existían) y el esperado quedó intacto.
- **Casos de borde** (8 tests): caso inexistente, falta de línea de esperado, tipos `msg`/`error_hijo` en el resumen, tabla sin operación, operación en minúsculas, PRE sin lecturas, error SQL, servidor distinto de `SYBASE02`, `resultado` por línea de comandos con caso inexistente.

## 5. Lo que no se verificó

- **No hubo ejecución contra una base real.** Sin `jaydebeapi` ni conexión, `correr_agente_04.py` se detiene en el paso 1; no se probó el árbol de hijos, el perfil ni `ejecutar_casos_qa.py` con casos reales.
- Los nombres de columna `numero` y `mensaje` de `cobis..cl_errores` (usados por `clasificar`) no se comprobaron contra la base.
- Solo se probó el formato de PRE de `sp_registra_orden`; otros SP pueden traer variantes.
- Efectos que ningún reverso por script elimina: triggers y auditoría en otras tablas, y contadores de secuencia (el propio flujo de C ya documenta que las secuencias no se restituyen).

## 6. Pendientes y decisiones abiertas

1. **H-63 (agente 02):** `main` dice "solo el agente 04 consulta datos, en solo lectura". Habilitar fixtures con restitución dentro del bucle del paso 5 requiere cambiar esa línea. Es política de proyecto: decidir antes de aplicar.
2. **Variables de entorno en el equipo del trabajo:** `.env` necesita `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` para que `correr_agente_04.py` pase del paso 1. `src/scripts/comprobar_entorno.py` indica qué falta.
3. **Corrida real** de `correr_agente_04.py --sin-ejecutar` con `sp_registra_orden` y, después, con ejecución en `SYBASE02`.
4. **6 casos excluidos** (TC11, 24, 26, 28, 33 y 34) por esperado no numérico (`RETURN @w_return`/`@w_error`): el agente 03 debe definir su resultado real.
5. **Fines de línea:** los archivos del zip mezclan CRLF y LF y `main` no tiene `.gitattributes`; considerar normalizarlos antes de integrar para no generar cambios falsos en `git diff`.
6. **Archivo suelto:** `_test_parse.py` en `feature/ai-roque` apunta a `insumos/sp_direccion_dml`, otro proyecto (no existe en `main`).

## 7. Cómo aplicarlo en el repositorio del trabajo

1. En el repo del trabajo, crear una rama a partir de `main`.
2. Traer esta rama: `git fetch <remoto personal> integracion-agente4-C` y copiar los 9 archivos (ver sección 3) o aplicar `parches/integracion-agente4-C.patch` con `git apply --3way`.
3. Borrar `.github/agents/transformador-plantilla-sp.agent.md`.
4. Correr `python -X utf8 -m pytest -q src/scripts` (esperado: 584 pasan).
5. Revisar el diff antes de cualquier commit.
