"""Pasos deterministas del transformador de plantilla. Herméticos: la conexión se simula, nunca se toca Sybase."""
import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import transformar_tc as t

DOC = """# Casos

### TC01 — Caso uno

#### Plantilla de ejecucion del SP

```sql
DECLARE @return_code int,
        @o_id int

EXEC @return_code = base..sp_x
    @i_a = 1,
    @o_id = NULL OUTPUT,
    @o_id = @o_id OUT

SELECT @return_code AS return_code, @o_id
GO
```

**Resultado esperado:** `RETURN @w_return`

---

### TC02 — Caso dos

```sql
EXEC @return_code = base..sp_x
    @i_a = 2,
    @o_msg = NULL OUTPUT

SELECT @return_code AS return_code
GO
```

**Resultado esperado:** `RETURN 0`
"""


class Respuesta:
    def __init__(self, resultados=(), errores=0, mensajes=()):
        self.res = {"resultados": list(resultados), "updates": [], "mensajes": list(mensajes),
                    "errores": errores, "incompleto": False}


class LimpiarTest(unittest.TestCase):
    def test_quita_duplicado_y_convierte_el_unico(self):
        nuevo, n = t.limpiar(DOC)
        self.assertEqual(n, 2)
        self.assertNotIn("NULL OUTPUT", nuevo)
        self.assertEqual(nuevo.count("@o_id = @o_id OUT"), 1)
        self.assertIn("@o_msg = @o_msg OUTPUT", nuevo)

    def test_sin_lineas_no_cambia(self):
        limpio, _ = t.limpiar(DOC)
        self.assertEqual(t.limpiar(limpio), (limpio, 0))


class CodificacionTest(unittest.TestCase):
    def test_detecta_interrogacion_por_acento(self):
        self.assertFalse(t.revisar_codificacion("Cuenta de dep?sito".encode("utf-8"))["ok"])

    def test_texto_correcto_y_signo_legitimo(self):
        self.assertTrue(t.revisar_codificacion("Depósito ¿ok? sí".encode("utf-8"))["ok"])

    def test_no_utf8(self):
        self.assertFalse(t.revisar_codificacion("Depósito".encode("latin-1"))["ok"])


class ClasificarTest(unittest.TestCase):
    def test_nativos_y_aplicacion(self):
        self.assertEqual(t.clasificar_codigo(2601)["categoria"], "DUPLICADO")
        self.assertEqual(t.clasificar_codigo(546)["categoria"], "FK")
        self.assertEqual(t.clasificar_codigo(515)["categoria"], "NOT_NULL")
        self.assertEqual(t.clasificar_codigo(38007)["categoria"], "APLICACION")
        self.assertEqual(t.clasificar_codigo(7)["categoria"], "DESCONOCIDO")

    def test_mensaje_del_catalogo(self):
        llamadas = []

        def lote(conn, sql):
            llamadas.append(sql)
            return {"resultados": [{"cols": ["mensaje"], "filas": [["  Texto del catálogo "]]}]}

        self.assertEqual(t.mensaje_catalogo(lote, None, 38007), "Texto del catálogo")
        self.assertIn("cobis..cl_errores", llamadas[0])
        self.assertIn("38007", llamadas[0])


class ResultadoTest(unittest.TestCase):
    def test_return_reemplaza_la_linea_del_caso(self):
        linea = t.linea_resultado("return", codigo="0", descripcion="Sin cambios", fecha="2026-12-09",
                                  outputs={"o_id": "5"})
        nuevo = t.poner_resultado(DOC, "TC01", linea)
        self.assertIn("**Resultado esperado:** `RETURN 0` — Sin cambios (verificado 2026-12-09). `o_id=5`.", nuevo)
        self.assertNotIn("@w_return", nuevo)
        self.assertIn("`RETURN 0`\n", nuevo.split("### TC02")[1])  # TC02 intacto

    def test_no_ejecutado_exige_razon(self):
        with self.assertRaises(ValueError):
            t.linea_resultado("no_ejecutado", razon=" ")
        linea = t.linea_resultado("no_ejecutado", razon="sin dato alcanzable", evidencias=["a", "b"])
        self.assertIn("No ejecutado — supuesto_controlado: sin dato alcanzable", linea)
        self.assertIn("iteración 2: b", linea)

    def test_error_hijo_exige_mensaje(self):
        with self.assertRaises(ValueError):
            t.linea_resultado("error_hijo", sp_hijo="sp_h")

    def test_caso_inexistente(self):
        with self.assertRaises(ValueError):
            t.poner_resultado(DOC, "TC99", "x")


class CierreTest(unittest.TestCase):
    def test_detecta_marcador_y_null_output(self):
        with TemporaryDirectory() as d:
            problemas = t.revisar_cierre(DOC, ruta_src=d)
        texto = " | ".join(problemas)
        self.assertIn("RETURN @w_return", texto)
        self.assertIn("NULL OUTPUT", texto)

    def test_temporal_sin_borrar(self):
        with TemporaryDirectory() as d:
            (Path(d) / "_exec_x_TC01.py").write_text("", encoding="utf-8")
            self.assertIn("temporal sin borrar: _exec_x_TC01.py", t.revisar_cierre(DOC, ruta_src=d))

    def test_resumen(self):
        nuevo = t.poner_resultado(DOC, "TC01", t.linea_resultado("no_ejecutado", razon="r"))
        self.assertEqual(t.resumen(nuevo)["no_ejecutado"], 1)
        self.assertEqual(t.resumen(nuevo)["return"], 1)


class EjecutarTest(unittest.TestCase):
    def _conectar(self, servidor, filas_return):
        import ejecutar_casos_qa as eq
        original = eq.ejecutar_lote

        class Conn:
            closed = False

            def close(self):
                self.closed = True

        def falso(conn, lote):
            if "@@servername" in lote:
                return Respuesta([{"cols": ["s"], "filas": [[servidor]]}]).res
            return Respuesta([{"cols": ["return_code", "o_id"], "filas": [filas_return]}]).res

        eq.ejecutar_lote = falso
        self.addCleanup(setattr, eq, "ejecutar_lote", original)
        return Conn

    def test_ejecuta_y_lee_retorno(self):
        conn = self._conectar("SYBASE02", ["0", "7"])
        res = t.ejecutar_tc(conn, DOC.replace("@o_id = NULL OUTPUT,\n    ", ""), "TC01", "SYBASE02")
        self.assertEqual((res["estado"], res["return_code"], res["outputs"]), ("EJECUTADO", "0", {"o_id": "7"}))

    def test_servidor_no_permitido(self):
        conn = self._conectar("PRODUCCION", ["0", "7"])
        res = t.ejecutar_tc(conn, DOC, "TC01", "SYBASE02")
        self.assertEqual(res["estado"], "SERVIDOR_NO_PERMITIDO")

    def test_sql_con_escritura_no_se_ejecuta(self):
        doc = DOC.replace("SELECT @return_code AS return_code, @o_id", "DELETE FROM t WHERE 1=1")
        res = t.ejecutar_tc(lambda: self.fail("no debe conectar"), doc, "TC01", "SYBASE02")
        self.assertEqual(res["estado"], "SQL_NO_PERMITIDO")


DOC_PRE = """# Casos

### TC01 — Caso con entidad existente

```sql
EXEC @return_code = base..sp_x
    @i_a = 1
GO
```

**PRE — Estado requerido en BD:**
```sql
-- Espera: filas
SELECT TOP 1 id FROM t WHERE k = 1
```

**Resultado esperado:** `RETURN 0`

---

### TC02 — Entidad inexistente

```sql
EXEC @return_code = base..sp_x
GO
```

**PRE — Estado requerido en BD:**
```sql
-- Espera: vacio
SELECT COUNT(1) AS n FROM t WHERE k = 99
```

**Resultado esperado:** `RETURN 5`

---

### TC03 — Sin anotacion

```sql
EXEC @return_code = base..sp_x
GO
```

**PRE — Estado requerido en BD:**
```sql
SELECT TOP 1 id FROM t
```

**Resultado esperado:** `RETURN 0`
"""


class FalsoLote:
    """ejecutar_lote simulado: devuelve tablas/conteos segun el texto de la sentencia."""

    def __init__(self, tablas=None, updates=None, errores=0):
        self.tablas = tablas or {}
        self.updates = updates or {}
        self.errores = errores
        self.ejecutadas = []

    def __call__(self, conn, sql):
        self.ejecutadas.append(sql)
        res = {"resultados": [], "updates": [], "mensajes": [], "errores": self.errores, "incompleto": False}
        if self.errores:
            res["mensajes"].append({"tipo": "ERROR", "numero": 207, "estado": "", "texto": "Invalid column name"})
        for clave, tabla in self.tablas.items():
            if clave in sql:
                res["resultados"].append(tabla)
        for clave, n in self.updates.items():
            if clave in sql:
                res["updates"].append(n)
        return res


def tabla(*filas, cols=("v",)):
    return {"cols": list(cols), "filas": [list(f) for f in filas]}


class PreTest(unittest.TestCase):
    def evaluar(self, pre, falso, dml=False):
        return t.evaluar_pre(falso, None, pre, ejecutar_dml=dml)

    def test_espera_filas_con_filas_es_ok(self):
        r = self.evaluar("-- Espera: filas\nSELECT id FROM t", FalsoLote({"FROM t": tabla(["1"])}))
        self.assertEqual(r["estado"], t.OK)

    def test_espera_filas_sin_filas_es_vacio_accidental(self):
        r = self.evaluar("-- Espera: filas\nSELECT id FROM t", FalsoLote({"FROM t": tabla()}))
        self.assertEqual(r["estado"], t.VACIO_ACCIDENTAL)

    def test_espera_vacio_con_filas_es_inesperado(self):
        r = self.evaluar("-- Espera: vacio\nSELECT id FROM t", FalsoLote({"FROM t": tabla(["1"], ["2"])}))
        self.assertEqual(r["estado"], t.CON_FILAS_INESPERADAS)

    def test_count_en_cero_cuenta_como_vacio(self):
        falso = FalsoLote({"COUNT": tabla(["0"], cols=("n",))})
        self.assertEqual(self.evaluar("-- Espera: vacio\nSELECT COUNT(1) AS n FROM t", falso)["estado"], t.OK)
        self.assertEqual(self.evaluar("-- Espera: filas\nSELECT COUNT(1) AS n FROM t", falso)["estado"],
                         t.VACIO_ACCIDENTAL)

    def test_count_mayor_que_cero_no_es_vacio(self):
        falso = FalsoLote({"COUNT": tabla(["3"], cols=("n",))})
        self.assertEqual(self.evaluar("-- Espera: vacio\nSELECT COUNT(1) AS n FROM t", falso)["estado"],
                         t.CON_FILAS_INESPERADAS)

    def test_sin_anotacion_no_clasifica(self):
        r = self.evaluar("SELECT id FROM t", FalsoLote({"FROM t": tabla()}))
        self.assertEqual(r["estado"], t.SIN_ANOTACION)

    def test_linea_base_con_su_propia_anotacion(self):
        pre = "-- Espera: vacio\nSELECT COUNT(1) AS n FROM t WHERE k = 1\n-- Espera: filas\nSELECT MAX(x) AS base FROM t"
        falso = FalsoLote({"COUNT": tabla(["0"], cols=("n",)), "MAX": tabla(["7"], cols=("base",))})
        r = self.evaluar(pre, falso)
        self.assertEqual(r["estado"], t.OK)
        self.assertEqual([i["espera"] for i in r["sentencias"]], ["vacio", "filas"])

    def test_error_sql_se_informa(self):
        r = self.evaluar("-- Espera: filas\nSELECT zzz FROM t", FalsoLote(errores=1))
        self.assertEqual(r["estado"], t.ERROR_SQL)
        self.assertIn("Invalid column name", r["sentencias"][0]["mensajes"][0])

    def test_dml_no_se_ejecuta_sin_autorizacion(self):
        falso = FalsoLote()
        r = self.evaluar("-- Espera: filas\nUPDATE t SET a = 1 WHERE k = 1", falso)
        self.assertEqual(r["sentencias"][0]["estado"], t.NO_EJECUTADO_DML)
        self.assertEqual(falso.ejecutadas, [])
        self.assertEqual(r["estado"], t.NO_VERIFICABLE)

    def test_update_con_cero_filas_es_accidental(self):
        r = self.evaluar("-- Espera: filas\nUPDATE t SET a = 1 WHERE k = 1", FalsoLote(updates={"UPDATE": 0}), dml=True)
        self.assertEqual(r["estado"], t.VACIO_ACCIDENTAL)

    def test_update_con_filas_es_ok(self):
        r = self.evaluar("-- Espera: filas\nUPDATE t SET a = 1 WHERE k = 1", FalsoLote(updates={"UPDATE": 2}), dml=True)
        self.assertEqual(r["estado"], t.OK)

    def test_delete_con_cero_filas_depende_de_la_anotacion(self):
        falso = FalsoLote(updates={"DELETE": 0})
        self.assertEqual(self.evaluar("-- Espera: vacio\nDELETE FROM t WHERE k = 1", falso, dml=True)["estado"], t.OK)
        self.assertEqual(self.evaluar("-- Espera: filas\nDELETE FROM t WHERE k = 1", falso, dml=True)["estado"],
                         t.VACIO_ACCIDENTAL)

    def test_pre_con_variables_no_es_verificable(self):
        r = self.evaluar("-- Espera: filas\nSELECT id FROM t WHERE k = @x", FalsoLote())
        self.assertEqual(r["estado"], t.NO_VERIFICABLE)

    def test_verificar_pre_rechaza_otro_servidor(self):
        import ejecutar_casos_qa as eq
        original = eq.ejecutar_lote
        eq.ejecutar_lote = lambda conn, sql: {"resultados": [{"cols": ["s"], "filas": [["PRODUCCION"]]}], "updates": [],
                                              "mensajes": [], "errores": 0, "incompleto": False}
        self.addCleanup(setattr, eq, "ejecutar_lote", original)

        class Conn:
            def close(self):
                pass

        res = t.verificar_pre(Conn, DOC_PRE, "TC01", "SYBASE02")
        self.assertEqual(res["estado"], "SERVIDOR_NO_PERMITIDO")

    def test_bloque_pre_y_espera(self):
        self.assertEqual(t.espera_de(t.bloque_pre(DOC_PRE, "TC01")), "filas")
        self.assertEqual(t.espera_de(t.bloque_pre(DOC_PRE, "TC02")), "vacio")
        self.assertIsNone(t.espera_de(t.bloque_pre(DOC_PRE, "TC03")))


class AvisosEsperaTest(unittest.TestCase):
    def test_avisa_pre_sin_anotacion(self):
        avisos = t.avisos_espera(DOC_PRE)
        self.assertTrue(any(a.startswith("TC03") and "no declara" in a for a in avisos))

    def test_titulo_de_ausencia_con_espera_vacio_no_avisa(self):
        self.assertFalse(any(a.startswith("TC02") for a in t.avisos_espera(DOC_PRE)))

    def test_espera_vacio_en_caso_de_exito_avisa(self):
        doc = DOC_PRE.replace("-- Espera: filas", "-- Espera: vacio", 1)
        self.assertTrue(any(a.startswith("TC01") and "Espera: vacio" in a for a in t.avisos_espera(doc)))

    def test_espera_filas_en_caso_de_ausencia_avisa(self):
        doc = DOC_PRE.replace("-- Espera: vacio", "-- Espera: filas", 1)
        self.assertTrue(any(a.startswith("TC02") and "Espera: filas" in a for a in t.avisos_espera(doc)))


DOC_C = """# Casos de Prueba - SP `sp_x`

### TC01 — Alta

**Tablas afectadas:** db..t_alta (INSERT), db..t_cfg (SELECT), db..t_mod (UPDATE)
**Resultado esperado:** `RETURN 0`

**PRE — Estado requerido en BD:**

```sql
-- PASO: VERIFICACION
-- NO_APLICA: la ficha no trae verificaciones ejecutables
-- PASO: ORIGINAL
SELECT * FROM db..t_alta WHERE id = 9
SELECT * FROM db..t_cfg WHERE k = 1
SELECT * FROM db..t_mod WHERE id = 3
-- respaldo
SELECT * INTO #o1 FROM db..t_alta WHERE id = 9
-- PASO: TRANSACCION
SELECT CASE WHEN @@trancount = 0 THEN 'CUMPLE' ELSE 'NO_CUMPLE' END AS chk_trancount_inicial
BEGIN TRAN caso_qa
-- PASO: PREPARACION
-- POR_PREPARAR: FALTA_PARAMETRO @i_x
```

**POST — Validaciones en BD:**

```sql
SELECT 1
```
"""


class FormatoAgente04Test(unittest.TestCase):
    def test_solo_evalua_las_lecturas_de_original_y_deduce_la_intencion(self):
        pre = t.pre_formato_c(t.bloque_pre(DOC_C, "TC01"), t.bloque_de(DOC_C, "TC01"))
        sentencias = t.sentencias_pre(pre)
        self.assertEqual([("SELECT", "vacio"), ("SELECT", "filas"), ("SELECT", "filas")],
                         [(v, e) for v, _, e in sentencias])
        self.assertNotIn("INTO", pre)
        self.assertNotIn("trancount", pre)

    def test_un_pre_sin_formato_del_agente_04_no_se_toca(self):
        self.assertIsNone(t.pre_formato_c("SELECT 1", ""))

    def test_no_avisa_por_falta_de_espera_en_ese_formato(self):
        self.assertEqual([], t.avisos_espera(DOC_C))

    def test_pre_detecta_vacio_accidental_y_colision(self):
        def lote(filas_por_tabla):
            def f(conn, sql):
                for tabla, filas in filas_por_tabla.items():
                    if tabla in sql:
                        return {"errores": [], "mensajes": [], "resultados": [{"cols": ["a"], "filas": filas}], "updates": []}
                return {"errores": [], "mensajes": [], "resultados": [{"cols": ["a"], "filas": []}], "updates": []}
            return f
        pre = t.pre_formato_c(t.bloque_pre(DOC_C, "TC01"), t.bloque_de(DOC_C, "TC01"))
        ok = t.evaluar_pre(lote({"t_cfg": [(1,)], "t_mod": [(3,)]}), None, pre)
        self.assertEqual(t.OK, ok["estado"])
        colision = t.evaluar_pre(lote({"t_alta": [(9,)], "t_cfg": [(1,)], "t_mod": [(3,)]}), None, pre)
        self.assertEqual(t.CON_FILAS_INESPERADAS, colision["estado"])
        accidente = t.evaluar_pre(lote({"t_cfg": [(1,)]}), None, pre)
        self.assertEqual(t.VACIO_ACCIDENTAL, accidente["estado"])


class BordesAgente04Test(unittest.TestCase):
    def _lote(self, resultado):
        return lambda conn, sql: resultado

    def test_observado_exige_caso_existente_y_linea_de_esperado(self):
        with self.assertRaises(ValueError):
            t.poner_observado(DOC, "TC99", "**Resultado esperado:** `RETURN 0`")
        sin_esperado = DOC_C.replace("**Resultado esperado:** `RETURN 0`\n", "")
        with self.assertRaises(ValueError):
            t.poner_observado(sin_esperado, "TC01", "**Resultado esperado:** `RETURN 0`")

    def test_observado_de_cada_tipo_se_cuenta_en_el_resumen(self):
        doc = DOC_C
        doc = t.poner_observado(doc, "TC01", t.linea_resultado("msg", msg=(546, 16, 0)))
        self.assertEqual(1, t.resumen(doc)["msg"])
        doc = t.poner_observado(doc, "TC01", t.linea_resultado("error_hijo", sp_hijo="sp_h", mensaje="m"))
        self.assertEqual({"msg": 0, "error_hijo": 1}, {k: t.resumen(doc)[k] for k in ("msg", "error_hijo")})
        self.assertEqual(1, doc.count("**Observado (agente 04):**"))

    def test_tabla_no_declarada_o_sin_operacion_espera_filas(self):
        doc = DOC_C.replace("**Tablas afectadas:** db..t_alta (INSERT), db..t_cfg (SELECT), db..t_mod (UPDATE)",
                            "**Tablas afectadas:** ninguna")
        pre = t.pre_formato_c(t.bloque_pre(doc, "TC01"), t.bloque_de(doc, "TC01"))
        self.assertEqual(["filas"] * 3, [e for _, _, e in t.sentencias_pre(pre)])

    def test_operacion_en_minusculas_y_prefijo_de_base(self):
        doc = DOC_C.replace("db..t_alta (INSERT)", "db..T_ALTA (insert)")
        pre = t.pre_formato_c(t.bloque_pre(doc, "TC01"), t.bloque_de(doc, "TC01"))
        self.assertEqual("vacio", t.sentencias_pre(pre)[0][2])

    def test_pre_sin_lecturas_no_es_verificable(self):
        doc = DOC_C.replace("SELECT * FROM db..t_alta WHERE id = 9\n", "").replace(
            "SELECT * FROM db..t_cfg WHERE k = 1\n", "").replace("SELECT * FROM db..t_mod WHERE id = 3\n", "")
        res = t.verificar_pre(lambda: (_ for _ in ()).throw(AssertionError("no debe conectar")), doc, "TC01", "SYBASE02")
        self.assertEqual(t.NO_VERIFICABLE, res["estado"])

    def test_error_sql_en_una_lectura_se_informa(self):
        pre = t.pre_formato_c(t.bloque_pre(DOC_C, "TC01"), t.bloque_de(DOC_C, "TC01"))
        res = t.evaluar_pre(self._lote({"errores": [1], "mensajes": [{"texto": "Msg 208"}], "resultados": [], "updates": []}),
                            None, pre)
        self.assertEqual(t.ERROR_SQL, res["estado"])

    def test_servidor_distinto_de_desarrollo_se_rechaza_sin_ejecutar_el_pre(self):
        ejecutadas = []

        class Conn:
            def close(self):
                pass

        import ejecutar_casos_qa as eq
        original = eq.ejecutar_lote
        eq.ejecutar_lote = lambda conn, sql: (ejecutadas.append(sql) or {"errores": [], "mensajes": [],
                                                                         "resultados": [{"cols": ["s"], "filas": [("SYBASE01",)]}],
                                                                         "updates": []})
        try:
            res = t.verificar_pre(lambda: Conn(), DOC_C, "TC01", "SYBASE02")
        finally:
            eq.ejecutar_lote = original
        self.assertEqual("SERVIDOR_NO_PERMITIDO", res["estado"])
        self.assertEqual(1, len(ejecutadas))  # solo la consulta del nombre del servidor

    def test_cli_resultado_con_caso_inexistente_falla(self):
        with TemporaryDirectory() as d:
            ruta = Path(d) / "doc.md"
            ruta.write_text(DOC_C, encoding="utf-8")
            with self.assertRaises(ValueError):
                t.main(["resultado", "--documento", str(ruta), "--tc", "TC99", "--tipo", "return", "--codigo", "0"])


class CliTest(unittest.TestCase):
    def test_limpiar_y_resultado_sobre_archivo(self):
        with TemporaryDirectory() as d:
            ruta = Path(d) / "doc.md"
            ruta.write_text(DOC, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(t.main(["limpiar", "--documento", str(ruta)]), 0)
                self.assertEqual(t.main(["resultado", "--documento", str(ruta), "--tc", "TC01", "--tipo", "return",
                                         "--codigo", "0"]), 0)
            texto = ruta.read_text(encoding="utf-8")
            self.assertNotIn("NULL OUTPUT", texto)
            self.assertIn("**Observado (agente 04):** `RETURN 0`", texto)

    def test_resumen_cuenta_lo_observado(self):
        antes = t.resumen(DOC)
        nuevo = t.poner_observado(DOC, "TC01", t.linea_resultado("no_ejecutado", razon="sin dato"))
        despues = t.resumen(nuevo)
        self.assertEqual(antes["total"], despues["total"])
        self.assertEqual(antes["no_ejecutado"] + 1, despues["no_ejecutado"])

    def test_resultado_no_reescribe_el_esperado_salvo_que_se_pida(self):
        esperado = [l for l in DOC.splitlines() if l.startswith("**Resultado esperado:**")]
        with TemporaryDirectory() as d:
            ruta = Path(d) / "doc.md"
            ruta.write_text(DOC, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                for codigo in ("0", "5"):  # repetir actualiza la misma línea, no la duplica
                    t.main(["resultado", "--documento", str(ruta), "--tc", "TC01", "--tipo", "return", "--codigo", codigo])
            texto = ruta.read_text(encoding="utf-8")
            self.assertEqual(1, texto.count("**Observado (agente 04):**"))
            self.assertIn("`RETURN 5`", texto)
            for linea in esperado:
                self.assertIn(linea, texto)
            with contextlib.redirect_stdout(io.StringIO()):
                t.main(["resultado", "--documento", str(ruta), "--tc", "TC01", "--tipo", "return", "--codigo", "7",
                        "--reemplazar-esperado"])
            self.assertIn("**Resultado esperado:** `RETURN 7`", ruta.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
