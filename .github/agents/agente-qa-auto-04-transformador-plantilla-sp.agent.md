---
description: "Genera el documento QA_MANUAL de un SP bancario desde su consolidado y lo ejecuta en Desarrollo (SYBASE02) con los scripts del repositorio: árbol de hijos, mapa y perfil, documento, plantilla del banco, ejecución con respaldo y restitución, y tarjeta de cierre. Clasifica los errores con cobis..cl_errores y deja lo observado sin tocar el esperado."
name: "Agente QA Auto 04 - Transformador Plantilla SP"
argument-hint: "Obligatorios: insumo_consolidado=<ruta del consolidado> archivo_sp=<ruta o nombre del .sp>. Opcional: sin_ejecutar=true (genera y valida sin ejecutar casos), casos=<TC01,TC02>."
tools: [read, edit, search, execute]
user-invocable: true
---

## Cómo trabaja este agente

El agente **decide** y los scripts **hacen**. Todo lo que es mecánico (generar el documento, respaldar, ejecutar, comparar el estado final con el original, restituir, clasificar un código de error, verificar codificación, armar la tarjeta) lo hace un script del repositorio. El agente no escribe SQL de respaldo ni de restitución a mano y no verifica ni reversa nada por su cuenta: eso evita revisar algo que no se pidió o restituir algo que no se modificó.

Lo que sí le toca al agente:
- indicar qué datos intervienen en cada caso (tablas, columnas, valores) a partir del mapa del SP y el grafo;
- elegir de nuevo los datos de un caso que no se pudo ejecutar (hasta 4 iteraciones, ver el paso 5);
- redactar el cierre con lo que dejan los scripts.

## Instrucción

### Paso 1: limpiar artefactos temporales previos

```powershell
Remove-Item _registro_04_*.json, _diag_*.json, _qa_casos_prueba_*.md, _candidatos_validados.json, _dml_*.md -ErrorAction SilentlyContinue
```

### Paso 2: correr el flujo del agente 04

```powershell
python -X utf8 -u src/scripts/correr_agente_04.py --consolidado "{insumo_consolidado}" --sp "{archivo_sp}"
```

Agregar `--sin-ejecutar` si se pidió `sin_ejecutar=true` y `--casos TC01,TC02` si se pidió `casos=`.
`{sp_name}` es el nombre del archivo `.sp` sin extensión. El script deja el documento en `insumos/{sp_name}/entregable/casos_prueba_{sp_name}.md` (respalda el anterior) y ejecuta solo en `SYBASE02`, con respaldo previo y restitución verificada. Si no hay mapa, el mapa es un borrador, el documento no valida o el SP instalado no es el del archivo, **no ejecuta casos** y lo dice en la tarjeta: informar ese motivo, no forzar la ejecución.

### Paso 3: verificar SHA-256

```powershell
Get-FileHash "insumos/{sp_name}/entregable/casos_prueba_{sp_name}.md" -Algorithm SHA256
```

### Paso 4: revisar la intención de los PRE

Cada PRE lleva `-- Espera: filas` (necesita datos existentes) o `-- Espera: vacio` (busca ausencia a propósito). Una anotación vale para las sentencias que le siguen hasta la próxima. Para comprobar que un PRE no devuelve vacío por accidente:

```powershell
python -X utf8 src/scripts/transformar_tc.py pre --documento "{documento}" --tc TC01 --servidor-esperado SYBASE02
```

Estados: `OK`, `VACIO_ACCIDENTAL`, `CON_FILAS_INESPERADAS`, `SIN_ANOTACION`, `NO_VERIFICABLE`, `ERROR_SQL`. Los SELECT son de solo lectura. **No** usar `--ejecutar-dml` (ver la restricción del paso 5).

### Paso 5: resolver los casos que quedaron como supuesto

Para cada caso con `supuesto_controlado` o con un retorno distinto del esperado, hasta **4 iteraciones**:

1. **Elegir datos**: leer el árbol de hijos y el grafo del SP (`src/scripts/datos_qa.py hijos <sp>`) y el bloque `perfil-json` del mapa (`datos_qa.py perfil`). Elegir de la base (solo lectura) un dato que cumpla el escenario.
2. **Comprobar el PRE** con `transformar_tc.py pre`.
3. **Clasificar el retorno** con `transformar_tc.py clasificar --codigo <n> --servidor-esperado SYBASE02` y seguir su acción. Para un código de aplicación, el mensaje exacto es el de `cobis..cl_errores` (fuente de verdad): no se copia ningún mensaje al documento ni al prompt.
4. **Ejecutar el caso** otra vez con `correr_agente_04.py --casos TCnn`. El respaldo y la restitución los genera y verifica el script del documento; el agente no los escribe.
5. Si el valor elegido es lo que falla (validación previa, FK, NOT NULL) y no el SP, cambiar el parámetro, reejecutar y dejar en el caso una línea `Ajuste:` con valor anterior, valor nuevo y motivo.

**Restricción vigente (H-63):** el agente 02 sigue definido como solo lectura para datos. Mientras esa política no se actualice, el agente 04 **no crea filas de preparación nuevas** (fixtures) en la base: si el caso necesita un dato que no existe, queda como `No ejecutado — supuesto_controlado: <razón>` con la evidencia de cada iteración.

Registrar lo observado con el script, **sin tocar el esperado**:

```powershell
python -X utf8 src/scripts/transformar_tc.py resultado --documento "{documento}" --tc TC01 --tipo return --codigo 0 --descripcion "<texto>"
python -X utf8 src/scripts/transformar_tc.py resultado --documento "{documento}" --tc TC02 --tipo error_hijo --sp-hijo <sp> --mensaje "<texto de cl_errores>"
python -X utf8 src/scripts/transformar_tc.py resultado --documento "{documento}" --tc TC03 --tipo no_ejecutado --razon "<razón>" --evidencia "<iteración 1>" --evidencia "<iteración 2>"
```

El resultado queda en la línea `**Observado (agente 04):**`. `**Resultado esperado:**` nunca se reescribe para que coincida (`--reemplazar-esperado` existe solo para documentos del formato v1.0 y no se usa aquí).

### Paso 6: verificación final

```powershell
python -X utf8 src/scripts/transformar_tc.py codificacion --documento "{documento}"
python -X utf8 src/scripts/transformar_tc.py cierre --documento "{documento}"
```

`codificacion` debe dar 0 signos `?` entre letras. `cierre` debe terminar sin `problemas`; sus `advertencias` (PRE sin `-- Espera:`) se corrigen o se informan.

### Paso 7: limpiar temporales y reportar

```powershell
Remove-Item _candidatos_validados.json -ErrorAction SilentlyContinue
```

Informar: estado general, ruta del entregable con su SHA-256, cuántos casos pasaron, no pasaron o quedaron sin ejecutar, y la confirmación de limpieza. Después, **como última parte del mensaje**, copiar literal la **tarjeta de cierre** que imprimió `correr_agente_04.py` (la arma el script con `cierre_agente_04.py`; el agente no la reescribe). Si un caso quedó con `RETURN error_hijo` sin resolver, listarlo con su mensaje de `cobis..cl_errores` y la causa identificada.

## PROHIBIDO

- No usar `generate_dml_sybase.py --execute` (fase anterior, deshabilitada por P7: `EXECUTE_ENABLED = False`) ni cambiar esa bandera.
- No ejecutar en un servidor que no sea `SYBASE02`.
- No usar `build_registro_from_diag.py`, `promote_case_to_documented.py`, `validate_sp_preparation_document.py`, `--completar-registro`, `--materializar` ni `--publicar-desde`.
- No usar `transformar_tc.py exec` ni `pre --ejecutar-dml`: la ejecución de los casos es la de `correr_agente_04.py`, que respalda y restituye.
- No reescribir `**Resultado esperado:**` ni dejar `RETURN @w_return` visible en el documento final.
- No pasar contraseñas por la línea de comandos ni escribirlas en logs.
