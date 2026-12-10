#!/usr/bin/env python
"""Pasos deterministas del agente 04 (agente-qa-auto-04-transformador-plantilla-sp).

Sirve a cualquier SP: no guarda códigos, tablas ni mensajes de un procedimiento concreto. Los mensajes de
aplicación se leen de cobis..cl_errores (fuente de verdad); aquí solo hay categorías de error nativas de Sybase.

  python -X utf8 src/scripts/transformar_tc.py exec        --documento <doc> --tc TC01 --servidor-esperado SYBASE02
  python -X utf8 src/scripts/transformar_tc.py clasificar  --codigo 2601 [--servidor-esperado SYBASE02]
  python -X utf8 src/scripts/transformar_tc.py pre         --documento <doc> --tc TC01 --servidor-esperado SYBASE02 [--ejecutar-dml]
  python -X utf8 src/scripts/transformar_tc.py resultado   --documento <doc> --tc TC01 --tipo return --codigo 0 --descripcion "..."
  python -X utf8 src/scripts/transformar_tc.py limpiar     --documento <doc>
  python -X utf8 src/scripts/transformar_tc.py codificacion --documento <doc>
  python -X utf8 src/scripts/transformar_tc.py cierre      --documento <doc>
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
ENCABEZADO_TC_RE = re.compile(r"^###\s+(TC\d+\w*)\b.*$", re.MULTILINE)
FIN_BLOQUE_RE = re.compile(r"^#{2,3}\s", re.MULTILINE)
NULL_OUT_RE = re.compile(r"^[ \t]*(@o_\w+)[ \t]*=[ \t]*NULL[ \t]+OUT(?:PUT)?[ \t]*(,?)[ \t]*\r?\n", re.MULTILINE | re.IGNORECASE)
RESULTADO_RE = re.compile(r"^\*\*Resultado esperado:\*\*.*$", re.MULTILINE)
RETURN_VAR_RE = re.compile(r"RETURN\s+@w_return", re.IGNORECASE)
INTERROGACION_RE = re.compile(r"(?<=[A-Za-zÁÉÍÓÚÜáéíóúüñÑ])\?(?=[A-Za-zÁÉÍÓÚÜáéíóúüñÑ])")
SQL_FENCE_RE = re.compile(r"```sql\s*\n(.*?)```", re.DOTALL)
PRE_BLOQUE_RE = re.compile(r"\*\*PRE\s*[—–\-]\s*Estado requerido en BD:\*\*\s*```sql\s*\n(.*?)```", re.DOTALL)
ESPERA_RE = re.compile(r"^[ \t]*--[ \t]*Espera:[ \t]*(filas|vac[ií]o)\b", re.MULTILINE | re.IGNORECASE)
VERBOS_DML = ("INSERT", "UPDATE", "DELETE")
ESCRITURA_BLOQUE_RE = re.compile(r"(?i)\b(insert|update|delete|drop|create|truncate|alter|grant|revoke)\b")

# Categorías nativas de Sybase: no pertenecen a ningún SP. Código → (categoría, acción).
CATEGORIAS = {
    "DUPLICADO": ("clave duplicada", "Reejecutar con otro valor de la clave; anotar la colisión.", (2601, 2627)),
    "FK": ("violación de clave foránea",
           "El camino ejecutado escribe un hijo sin su padre: cambiar el parámetro que elige esa rama "
           "(leerlo en el código del SP) o crear el padre en el fixture con su POST.", (546, 547)),
    "NOT_NULL": ("nulo en columna obligatoria", "Error del EXEC o del dato, no del SP: pasar un valor real.", (515,)),
    "CONVERSION": ("conversión o valor fuera de rango",
                   "Registrar `Msg n, Level n, State n` como resultado si es el efecto buscado; si no, corregir el valor.",
                   (241, 242, 245, 247, 249, 256, 257, 8114)),
    "SP_NO_EXISTE": ("procedimiento u objeto inexistente", "Verificar base, nombre y permisos antes de seguir.", (208, 2812)),
    "SINTAXIS": ("sintaxis o variable no declarada", "Corregir el EXEC del documento.", (102, 137, 156, 170, 174)),
    "BLOQUEO": ("bloqueo o transacción", "Reintentar; confirmar trancount 0 antes de continuar.", (1205, 3902, 3903)),
}
ACCION_APLICACION = ("error de aplicación (catálogo cl_errores)",
                     "`RETURN error_hijo` con el texto del catálogo. Identificar en el código del SP qué dato de la "
                     "base provoca esa validación y elegir un valor que ya la cumpla; no modificar configuración compartida.")
ACCION_DESCONOCIDO = ("código no categorizado", "Leer el código del SP o del hijo que lo emite; consultar cl_errores.")


def clasificar_codigo(codigo):
    """{codigo, categoria, descripcion, accion}. Solo conoce categorías nativas; el mensaje de aplicación va aparte."""
    codigo = int(codigo)
    for nombre, (descripcion, accion, codigos) in CATEGORIAS.items():
        if codigo in codigos:
            return {"codigo": codigo, "categoria": nombre, "descripcion": descripcion, "accion": accion}
    if codigo >= 20000:
        descripcion, accion = ACCION_APLICACION
        return {"codigo": codigo, "categoria": "APLICACION", "descripcion": descripcion, "accion": accion}
    descripcion, accion = ACCION_DESCONOCIDO
    return {"codigo": codigo, "categoria": "DESCONOCIDO", "descripcion": descripcion, "accion": accion}


def mensaje_catalogo(ejecutar_lote, conn, codigo):
    """Texto de cobis..cl_errores para un código, o None si no existe. Solo lectura."""
    res = ejecutar_lote(conn, "SELECT mensaje FROM cobis..cl_errores WHERE numero = %d" % int(codigo))
    for tabla in res["resultados"]:
        if tabla["filas"]:
            return (tabla["filas"][0][0] or "").strip()
    return None


# ── documento ──

def bloques(texto):
    """{tc: (inicio, fin)} con las posiciones del bloque de cada caso."""
    posiciones = {}
    for m in ENCABEZADO_TC_RE.finditer(texto):
        sig = FIN_BLOQUE_RE.search(texto, m.end())
        posiciones[m.group(1)] = (m.start(), sig.start() if sig else len(texto))
    return posiciones


def bloque_de(texto, tc):
    pos = bloques(texto).get(tc)
    if pos is None:
        raise ValueError("el documento no tiene el caso %s" % tc)
    return texto[pos[0]:pos[1]]


def sql_de_ejecucion(bloque):
    """Primer bloque ```sql del caso (plantilla de ejecución del SP)."""
    m = SQL_FENCE_RE.search(bloque)
    if not m:
        raise ValueError("el caso no trae bloque sql de ejecución")
    return m.group(1).strip()


# ── limpiar ──

def limpiar(texto):
    """(texto, n): quita `@o_x = NULL OUTPUT`. Si el EXEC no trae `@o_x = @o_x OUT`, lo convierte en esa forma."""
    cuenta = 0
    salida = []
    # se trabaja por caso para decidir con las líneas del mismo EXEC
    pos_orden = sorted(bloques(texto).values())
    cursor = 0
    for inicio, fin in pos_orden:
        salida.append(texto[cursor:inicio])
        bloque = texto[inicio:fin]

        def reemplazo(m, bloque=bloque):
            nonlocal cuenta
            nombre = m.group(1)
            cuenta += 1
            if re.search(r"(?im)^\s*%s\s*=\s*%s\s+OUT(?:PUT)?\b" % (re.escape(nombre), re.escape(nombre)), bloque):
                return ""
            return "    %s = %s OUTPUT%s\n" % (nombre, nombre, m.group(2))

        salida.append(NULL_OUT_RE.sub(reemplazo, bloque))
        cursor = fin
    salida.append(texto[cursor:])
    nuevo = "".join(salida)
    # una coma sobrante antes de `SELECT`/`GO` tras quitar la última línea de parámetros
    nuevo = re.sub(r",([ \t]*\r?\n[ \t]*\r?\n?[ \t]*(?:SELECT|GO)\b)", r"\1", nuevo)
    return nuevo, cuenta


# ── codificación ──

def revisar_codificacion(datos):
    """{ok, caracteres_reemplazo, interrogaciones_en_palabras, lineas}: UTF-8 estricto y sin `?` por acento."""
    try:
        texto = datos.decode("utf-8")
    except UnicodeDecodeError as exc:
        return {"ok": False, "error": "no es UTF-8: %s" % exc, "caracteres_reemplazo": 0,
                "interrogaciones_en_palabras": 0, "lineas": []}
    lineas = [i + 1 for i, linea in enumerate(texto.splitlines()) if INTERROGACION_RE.search(linea)]
    reemplazo = texto.count("\ufffd")
    return {"ok": not lineas and reemplazo == 0, "caracteres_reemplazo": reemplazo,
            "interrogaciones_en_palabras": len(INTERROGACION_RE.findall(texto)), "lineas": lineas[:20]}


# ── resultado esperado ──

def linea_resultado(tipo, codigo=None, descripcion="", fecha=None, outputs=None, msg=None, sp_hijo="",
                    mensaje="", razon="", evidencias=None):
    fecha = fecha or datetime.date.today().isoformat()
    if tipo == "return":
        salida = "`RETURN %s`" % int(codigo)
        if descripcion:
            salida += " — %s (verificado %s)." % (descripcion.rstrip("."), fecha)
        if outputs:
            salida += " " + ", ".join("`%s=%s`" % (k, v) for k, v in outputs.items()) + "."
        return "**Resultado esperado:** " + salida
    if tipo == "msg":
        n, nivel, estado = msg
        return "**Resultado esperado:** `Msg %d, Level %d, State %d`%s" % (
            n, nivel, estado, " — %s (verificado %s)." % (descripcion.rstrip("."), fecha) if descripcion else "")
    if tipo == "error_hijo":
        if not (sp_hijo and mensaje):
            raise ValueError("error_hijo exige --sp-hijo y --mensaje (texto de cl_errores)")
        return "**Resultado esperado:** `RETURN error_hijo` — %s: %s (%s)%s" % (
            sp_hijo, mensaje, fecha, " " + descripcion if descripcion else "")
    if tipo == "no_ejecutado":
        if not razon.strip():
            raise ValueError("no_ejecutado exige --razon")
        salida = "**Resultado esperado:** `No ejecutado — supuesto_controlado: %s`" % razon.strip()
        if evidencias:
            salida += " Evidencia: " + " | ".join("iteración %d: %s" % (i + 1, e) for i, e in enumerate(evidencias))
        return salida
    raise ValueError("tipo desconocido: %s" % tipo)


def poner_resultado(texto, tc, linea):
    pos = bloques(texto).get(tc)
    if pos is None:
        raise ValueError("el documento no tiene el caso %s" % tc)
    inicio, fin = pos
    bloque = texto[inicio:fin]
    if not RESULTADO_RE.search(bloque):
        raise ValueError("el caso %s no trae la línea **Resultado esperado:**" % tc)
    return texto[:inicio] + RESULTADO_RE.sub(lambda _m: linea, bloque, count=1) + texto[fin:]


OBSERVADO_PREFIJO = "**Observado (agente 04):** "


def poner_observado(texto, tc, linea):
    """Deja lo observado en su propia línea, justo debajo de **Resultado esperado:**, sin tocar el esperado
    (en el flujo QA_MANUAL el esperado nunca se reescribe para que coincida con lo observado)."""
    pos = bloques(texto).get(tc)
    if pos is None:
        raise ValueError("el documento no tiene el caso %s" % tc)
    inicio, fin = pos
    bloque = texto[inicio:fin]
    m = RESULTADO_RE.search(bloque)
    if not m:
        raise ValueError("el caso %s no trae la línea **Resultado esperado:**" % tc)
    observado = OBSERVADO_PREFIJO + linea.split("** ", 1)[1] if "** " in linea else OBSERVADO_PREFIJO + linea
    previa = re.compile(r"^" + re.escape(OBSERVADO_PREFIJO) + r".*$", re.MULTILINE)
    if previa.search(bloque):
        bloque = previa.sub(lambda _m: observado, bloque, count=1)
    else:
        bloque = bloque[:m.end()] + "\n" + observado + bloque[m.end():]
    return texto[:inicio] + bloque + texto[fin:]


# ── cierre ──

def revisar_cierre(texto, ruta_src=SRC):
    """Lista de problemas del documento antes de entregarlo (vacía = listo)."""
    problemas = []
    if RETURN_VAR_RE.search(texto):
        problemas.append("queda `RETURN @w_return` en el documento")
    if NULL_OUT_RE.search(texto):
        problemas.append("quedan líneas `@o_x = NULL OUTPUT`")
    cod = revisar_codificacion(texto.encode("utf-8"))
    if not cod["ok"]:
        problemas.append("codificación: %d `?` entre letras, %d caracteres de reemplazo"
                         % (cod["interrogaciones_en_palabras"], cod["caracteres_reemplazo"]))
    for patron in ("_diag_*.py", "_exec_*.py"):
        for archivo in Path(ruta_src).glob(patron):
            problemas.append("temporal sin borrar: %s" % archivo.name)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import validate_external_tc
    resultado = validate_external_tc.validate(texto)
    violaciones = resultado[0] if isinstance(resultado, tuple) else resultado
    for v in violaciones:
        problemas.append("validador %s (línea %s): %s" % (v.get("tipo"), v.get("linea"), v.get("detalle", "")))
    return problemas


def resumen(texto):
    """Conteo de casos por tipo de resultado: el de la línea **Observado (agente 04):** si el agente ya resolvió el
    caso; si no, el de **Resultado esperado:**."""
    conteo = {"total": 0, "return": 0, "msg": 0, "error_hijo": 0, "no_ejecutado": 0, "sin_resultado": 0}
    for tc in bloques(texto):
        conteo["total"] += 1
        bloque = bloque_de(texto, tc)
        m = (re.search(r"^" + re.escape(OBSERVADO_PREFIJO) + r".*$", bloque, re.MULTILINE)
             or RESULTADO_RE.search(bloque))
        linea = m.group(0) if m else ""
        if "No ejecutado" in linea:
            conteo["no_ejecutado"] += 1
        elif "RETURN error_hijo" in linea:
            conteo["error_hijo"] += 1
        elif re.search(r"RETURN\s+-?\d+", linea):
            conteo["return"] += 1
        elif re.search(r"Msg\s+\d+", linea):
            conteo["msg"] += 1
        else:
            conteo["sin_resultado"] += 1
    return conteo


# ── exec ──

def ejecutar_tc(conectar, texto, tc, servidor_esperado):
    """Ejecuta el EXEC del caso en una conexión propia y devuelve {estado, return_code, outputs, mensajes}."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ejecutar_casos_qa as eq
    sql = sql_de_ejecucion(bloque_de(texto, tc))
    codigo = eq._codigo_sql(sql)
    if eq.PROHIBIDAS_RE.search(codigo) or ESCRITURA_BLOQUE_RE.search(codigo):
        return {"estado": "SQL_NO_PERMITIDO", "tc": tc, "return_code": None, "outputs": {}, "mensajes": []}
    conn = conectar()
    try:
        servidor = (eq.escalar(eq.ejecutar_lote(conn, "SELECT @@servername")) or "").strip()
        if not eq.servidor_permitido(servidor, servidor_esperado):
            return {"estado": "SERVIDOR_NO_PERMITIDO", "tc": tc, "servidor": servidor, "return_code": None,
                    "outputs": {}, "mensajes": []}
        salida = {"estado": "EJECUTADO", "tc": tc, "servidor": servidor, "return_code": None, "outputs": {},
                  "mensajes": []}
        for lote in eq.lotes_de(sql):
            res = eq.ejecutar_lote(conn, lote)
            salida["mensajes"].extend(res["mensajes"])
            for tabla in res["resultados"]:
                if "return_code" in [c.lower() for c in tabla["cols"]] and tabla["filas"]:
                    fila = tabla["filas"][0]
                    for col, valor in zip(tabla["cols"], fila):
                        if col.lower() == "return_code":
                            salida["return_code"] = valor
                        else:
                            salida["outputs"][col] = valor
            if res["errores"]:
                salida["estado"] = "ERROR_EN_EXEC"
        return salida
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - cierre best-effort
            pass


# ── pre: ¿el PRE devuelve (o afecta) lo que el caso espera? ──

OK, VACIO_ACCIDENTAL, CON_FILAS_INESPERADAS = "OK", "VACIO_ACCIDENTAL", "CON_FILAS_INESPERADAS"
SIN_ANOTACION, NO_VERIFICABLE, NO_EJECUTADO_DML, ERROR_SQL = "SIN_ANOTACION", "NO_VERIFICABLE", "NO_EJECUTADO_DML", "ERROR_SQL"
ESTADOS_MALOS = (VACIO_ACCIDENTAL, CON_FILAS_INESPERADAS, ERROR_SQL)


def bloque_pre(texto, tc):
    """SQL del bloque PRE del caso, o None si no tiene."""
    m = PRE_BLOQUE_RE.search(bloque_de(texto, tc))
    return m.group(1).strip() if m else None


def espera_de(pre_sql):
    """'filas' | 'vacio' | None según la línea `-- Espera:` del PRE."""
    m = ESPERA_RE.search(pre_sql or "")
    if not m:
        return None
    return "vacio" if m.group(1).lower().startswith("vac") else "filas"


def _lotes(sql):
    lotes, actual = [], []
    for linea in (sql or "").splitlines():
        if linea.strip().upper() == "GO":
            if "".join(actual).strip():
                lotes.append("\n".join(actual))
            actual = []
        else:
            actual.append(linea)
    if "".join(actual).strip():
        lotes.append("\n".join(actual))
    return lotes


def _valor_espera(m):
    return "vacio" if m.group(1).lower().startswith("vac") else "filas"


def sentencias_pre(pre_sql):
    """[(verbo, texto, espera)] o None si no es separable con seguridad.

    Cada línea `-- Espera:` vale para las sentencias que le siguen hasta la próxima anotación (así una
    consulta de línea base puede llevar `-- Espera: filas` dentro de un PRE que espera vacío). Lo que
    quede antes de la primera anotación hereda el valor de esa primera anotación."""
    import sql_readonly_guard as guard
    segmentos, actual, lineas = [], espera_de(pre_sql), []
    for linea in (pre_sql or "").splitlines():
        m = ESPERA_RE.match(linea)
        if m:
            segmentos.append((actual, "\n".join(lineas)))
            actual, lineas = _valor_espera(m), []
        else:
            lineas.append(linea)
    segmentos.append((actual, "\n".join(lineas)))
    sentencias = []
    for espera, texto in segmentos:
        for lote in _lotes(texto):
            limpio = guard.strip_sql_comments(lote)
            if not limpio.strip():
                continue
            if "@" in limpio:  # variables: el lote no se puede partir sin perder su contexto
                return None
            partes = guard.split_sql_statements(limpio)
            if not partes:
                return None
            for parte in partes:
                m = re.match(r"\s*([A-Za-z]+)\b", parte)
                sentencias.append(((m.group(1).upper() if m else ""), parte.strip(), espera))
    return sentencias


def es_vacio(tabla):
    """Un SELECT es 'vacío' si no trae filas, o si trae una sola fila con todo numérico en 0 (COUNT/EXISTS)."""
    filas = tabla["filas"]
    if not filas:
        return True
    if len(filas) == 1:
        try:
            return all(v is not None and float(v) == 0 for v in filas[0])
        except (TypeError, ValueError):
            return False
    return False


def veredicto_select(espera, tabla):
    if espera is None:
        return SIN_ANOTACION
    vacio = es_vacio(tabla)
    if espera == "filas":
        return VACIO_ACCIDENTAL if vacio else OK
    return OK if vacio else CON_FILAS_INESPERADAS


def veredicto_dml(verbo, espera, afectadas):
    """UPDATE/INSERT deben afectar filas. DELETE: 0 filas solo es normal si el PRE declara que espera vacío."""
    if afectadas is None:
        return NO_VERIFICABLE
    if afectadas > 0:
        return OK
    if verbo == "DELETE" and espera == "vacio":
        return OK
    return VACIO_ACCIDENTAL


def evaluar_pre(ejecutar_lote, conn, pre_sql, ejecutar_dml=False, prohibidas=None, escritura=None):
    """Ejecuta cada sentencia del PRE por separado (misma conexión) y la compara con `-- Espera:`.
    Los SELECT son de solo lectura. El DML solo corre con ejecutar_dml=True (fixture autorizado)."""
    import sql_readonly_guard as guard
    espera = espera_de(pre_sql)
    sentencias = sentencias_pre(pre_sql)
    salida = {"espera": espera, "sentencias": [], "estado": OK}
    if sentencias is None:
        salida["estado"] = NO_VERIFICABLE
        salida["motivo"] = "el PRE usa variables o no se puede separar en sentencias"
        return salida
    for n, (verbo, texto, esp) in enumerate(sentencias, 1):
        item = {"n": n, "verbo": verbo, "espera": esp}
        if verbo == "SELECT":
            seguro, _ = guard.is_strictly_readonly_query(texto)
            if not seguro:
                item["estado"] = NO_VERIFICABLE
            else:
                res = ejecutar_lote(conn, texto)
                if res["errores"]:
                    item["estado"], item["mensajes"] = ERROR_SQL, [m["texto"] for m in res["mensajes"]]
                elif not res["resultados"]:
                    item["estado"] = NO_VERIFICABLE
                else:
                    tabla = res["resultados"][0]
                    item["filas"] = len(tabla["filas"])
                    item["estado"] = veredicto_select(esp, tabla)
        elif verbo in VERBOS_DML:
            if prohibidas is not None and prohibidas.search(texto):
                item["estado"] = NO_VERIFICABLE
            elif not ejecutar_dml:
                item["estado"] = NO_EJECUTADO_DML
            else:
                res = ejecutar_lote(conn, texto)
                if res["errores"]:
                    item["estado"], item["mensajes"] = ERROR_SQL, [m["texto"] for m in res["mensajes"]]
                else:
                    afectadas = res["updates"][0] if res["updates"] else None
                    item["afectadas"] = afectadas
                    item["estado"] = veredicto_dml(verbo, esp, afectadas)
        else:
            item["estado"] = NO_VERIFICABLE
        salida["sentencias"].append(item)
    estados = [i["estado"] for i in salida["sentencias"]]
    for malo in ESTADOS_MALOS:
        if malo in estados:
            salida["estado"] = malo
            return salida
    if espera is None and any(v == "SELECT" for v, _, _ in sentencias):
        salida["estado"] = SIN_ANOTACION
    elif NO_VERIFICABLE in estados or NO_EJECUTADO_DML in estados:
        salida["estado"] = NO_VERIFICABLE
    return salida


# ── PRE del formato QA_MANUAL del agente 04 (PASO: VERIFICACION / ORIGINAL / PREPARACION / TRANSACCION) ──

PASO_RE = re.compile(r"^--\s*PASO:\s*(\w+)", re.IGNORECASE)
OPERACION_TABLA_RE = re.compile(r"([\w.]+)\s*\((INSERT|UPDATE|DELETE|SELECT)\)", re.IGNORECASE)


def pre_formato_c(pre_sql, bloque):
    """Convierte el PRE generado por el agente 04 en un PRE con `-- Espera:`, o None si no tiene ese formato.

    Solo se evalúan las lecturas de `-- PASO: VERIFICACION` y `-- PASO: ORIGINAL` (SELECT sin INTO). El respaldo,
    la transacción y la preparación los ejecuta el script del documento y no se tocan aquí. La intención se deduce
    de la operación que el caso declara sobre cada tabla en **Tablas afectadas:** (INSERT: la fila no debe existir;
    UPDATE, DELETE y SELECT: debe existir), de modo que no hace falta anotarla a mano."""
    if not re.search(r"(?im)^--\s*PASO:\s*ORIGINAL", pre_sql or ""):
        return None
    operaciones = {}
    declaradas = re.search(r"\*\*Tablas afectadas:\*\*(.*)", bloque or "")
    for tabla, op in OPERACION_TABLA_RE.findall(declaradas.group(1) if declaradas else ""):
        operaciones[tabla.lower()] = op.upper()
    salida, paso = [], None
    for linea in pre_sql.splitlines():
        m = PASO_RE.match(linea.strip())
        if m:
            paso = m.group(1).upper()
            continue
        if paso not in ("VERIFICACION", "ORIGINAL"):
            continue
        s = linea.strip()
        if not s or s.startswith("--") or not re.match(r"(?i)select\b", s) or re.search(r"(?i)\binto\b", s):
            continue
        tabla = re.search(r"(?i)\bfrom\s+([\w.#]+)", s)
        op = operaciones.get(tabla.group(1).lower()) if tabla else None
        salida.append("-- Espera: %s" % ("vacio" if op == "INSERT" else "filas"))
        salida.append(s)
    return "\n".join(salida)


def verificar_pre(conectar, texto, tc, servidor_esperado, ejecutar_dml=False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ejecutar_casos_qa as eq
    pre = bloque_pre(texto, tc)
    if pre is None:
        return {"tc": tc, "estado": SIN_ANOTACION, "motivo": "el caso no trae bloque PRE", "sentencias": []}
    convertido = pre_formato_c(pre, bloque_de(texto, tc))
    pre = pre if convertido is None else convertido
    if not pre.strip():
        return {"tc": tc, "estado": NO_VERIFICABLE, "motivo": "el PRE no trae lecturas de VERIFICACION ni ORIGINAL",
                "sentencias": []}
    conn = conectar()
    try:
        servidor = (eq.escalar(eq.ejecutar_lote(conn, "SELECT @@servername")) or "").strip()
        if not eq.servidor_permitido(servidor, servidor_esperado):
            return {"tc": tc, "estado": "SERVIDOR_NO_PERMITIDO", "servidor": servidor, "sentencias": []}
        res = evaluar_pre(eq.ejecutar_lote, conn, pre, ejecutar_dml=ejecutar_dml, prohibidas=eq.PROHIBIDAS_RE)
        res["tc"] = tc
        return res
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - cierre best-effort
            pass


# ── coherencia de la anotación `-- Espera:` con el caso (heurística, solo avisa) ──

PALABRAS_AUSENCIA = re.compile(r"(?i)\b(inexistent\w*|no existe\w*|sin\s+(?:cuenta|fila|registro|dato)\w*|ausen\w*|no encontrad\w*)")


def avisos_espera(texto):
    """[aviso] de PRE sin `-- Espera:` o con una anotación que contradice el propósito del caso."""
    avisos = []
    for tc in bloques(texto):
        bloque = bloque_de(texto, tc)
        pre = bloque_pre(texto, tc)
        if pre is None:
            continue
        if pre_formato_c(pre, bloque) is not None:
            continue  # formato del agente 04: la intención se deduce de las operaciones de la tabla
        espera = espera_de(pre)
        if espera is None:
            avisos.append("%s: el PRE no declara `-- Espera: filas|vacio`" % tc)
            continue
        titulo = bloque.splitlines()[0]
        resultado = RESULTADO_RE.search(bloque)
        resultado = resultado.group(0) if resultado else ""
        ausencia = bool(PALABRAS_AUSENCIA.search(titulo))
        exito = bool(re.search(r"RETURN\s+0\b", resultado))
        if espera == "vacio" and exito and not ausencia:
            avisos.append("%s: `Espera: vacio` en un caso de éxito (RETURN 0) cuyo título no habla de ausencia" % tc)
        if espera == "filas" and ausencia:
            avisos.append("%s: `Espera: filas` en un caso cuyo título habla de ausencia" % tc)
    return avisos


# ── línea de comandos ──

def _leer(ruta):
    return Path(ruta).read_text(encoding="utf-8")


def _escribir(ruta, texto):
    Path(ruta).write_text(texto, encoding="utf-8", newline="")


def _json_safe(valor):
    if isinstance(valor, (str, int, float, bool)) or valor is None:
        return valor
    if isinstance(valor, dict):
        return {str(k): _json_safe(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_json_safe(v) for v in valor]
    return str(valor)


def main(argv=None, conectar=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Pasos deterministas del transformador de plantilla")
    sub = p.add_subparsers(dest="comando", required=True)
    for nombre in ("exec", "resultado", "limpiar", "codificacion", "cierre"):
        s = sub.add_parser(nombre)
        s.add_argument("--documento", required=True)
    s = sub.choices["exec"]
    s.add_argument("--tc", required=True)
    s.add_argument("--servidor-esperado", required=True)
    s = sub.choices["resultado"]
    s.add_argument("--tc", required=True)
    s.add_argument("--tipo", required=True, choices=("return", "msg", "error_hijo", "no_ejecutado"))
    s.add_argument("--codigo")
    s.add_argument("--descripcion", default="")
    s.add_argument("--msg", help="n,level,state")
    s.add_argument("--sp-hijo", default="")
    s.add_argument("--mensaje", default="")
    s.add_argument("--razon", default="")
    s.add_argument("--evidencia", action="append", default=[])
    s.add_argument("--reemplazar-esperado", action="store_true",
                   help="reescribe **Resultado esperado:** (solo para documentos v1.0); por defecto el resultado "
                        "va en la línea **Observado (agente 04):** y el esperado no se toca")
    s.add_argument("--output", action="append", default=[], help="nombre=valor")
    s = sub.add_parser("pre")
    s.add_argument("--documento", required=True)
    s.add_argument("--tc", required=True)
    s.add_argument("--servidor-esperado", required=True)
    s.add_argument("--ejecutar-dml", action="store_true",
                   help="ejecuta también el INSERT/UPDATE/DELETE del PRE (fixture en SYBASE02); sin esto solo se leen los SELECT")
    s = sub.add_parser("clasificar")
    s.add_argument("--codigo", required=True, type=int)
    s.add_argument("--servidor-esperado", default="")
    args = p.parse_args(argv)

    if args.comando == "clasificar":
        info = clasificar_codigo(args.codigo)
        if info["categoria"] == "APLICACION" and args.servidor_esperado:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import ejecutar_casos_qa as eq
            conn = (conectar or eq.conectar_sybase)()
            try:
                info["mensaje_catalogo"] = mensaje_catalogo(eq.ejecutar_lote, conn, args.codigo)
            finally:
                conn.close()
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    texto = _leer(args.documento)
    if args.comando == "exec":
        if conectar is None:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import ejecutar_casos_qa as eq
            conectar = eq.conectar_sybase
        res = ejecutar_tc(conectar, texto, args.tc, args.servidor_esperado)
        print(json.dumps(_json_safe(res), ensure_ascii=False, indent=2))
        return 0 if res["estado"] == "EJECUTADO" else 1
    if args.comando == "pre":
        if conectar is None:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import ejecutar_casos_qa as eq
            conectar = eq.conectar_sybase
        res = verificar_pre(conectar, texto, args.tc, args.servidor_esperado, ejecutar_dml=args.ejecutar_dml)
        print(json.dumps(_json_safe(res), ensure_ascii=False, indent=2))
        return 1 if res["estado"] in ESTADOS_MALOS + ("SERVIDOR_NO_PERMITIDO",) else 0
    if args.comando == "resultado":
        msg = tuple(int(x) for x in args.msg.split(",")) if args.msg else None
        outputs = dict(o.split("=", 1) for o in args.output) or None
        linea = linea_resultado(args.tipo, codigo=args.codigo, descripcion=args.descripcion, msg=msg,
                                sp_hijo=args.sp_hijo, mensaje=args.mensaje, razon=args.razon,
                                evidencias=args.evidencia, outputs=outputs)
        poner = poner_resultado if args.reemplazar_esperado else poner_observado
        _escribir(args.documento, poner(texto, args.tc, linea))
        print(linea)
        return 0
    if args.comando == "limpiar":
        nuevo, n = limpiar(texto)
        if n:
            _escribir(args.documento, nuevo)
        print(json.dumps({"lineas_corregidas": n}))
        return 0
    if args.comando == "codificacion":
        res = revisar_codificacion(Path(args.documento).read_bytes())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.comando == "cierre":
        problemas = revisar_cierre(texto)
        print(json.dumps({"resumen": resumen(texto), "problemas": problemas, "advertencias": avisos_espera(texto)},
                         ensure_ascii=False, indent=2))
        return 0 if not problemas else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
