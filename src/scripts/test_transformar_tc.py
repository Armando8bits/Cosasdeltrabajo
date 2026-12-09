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
