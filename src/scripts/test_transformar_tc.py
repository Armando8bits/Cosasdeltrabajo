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
            self.assertIn("`RETURN 0`", texto)


if __name__ == "__main__":
    unittest.main()
