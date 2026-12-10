"""Validador de documentos externos: etiqueta de no ejecutado y PRE que espera vacío. Herméticos, sin BD."""
import unittest

import validate_external_tc as v

DOC = """# Casos de Prueba - SP `sp_x`

### TC01 — Con entidad existente

**PRE — Estado requerido en BD:**
```sql
-- Espera: filas
SELECT TOP 1 id FROM db..t WHERE k = 1
```

**Resultado esperado:** `RETURN 0`

---

### TC02 — Entidad inexistente

**PRE — Estado requerido en BD:**
```sql
-- Espera: vacio
SELECT TOP 1 id FROM db..t WHERE k = 99
```

**Resultado esperado:** `RETURN 5`

---

### TC03 — Sin anotación

**PRE — Estado requerido en BD:**
```sql
SELECT TOP 1 id FROM db..t WHERE k = 2
```

**Resultado esperado:** `RETURN 0`
"""


def tipos_return(resultado):
    violaciones = resultado[0] if isinstance(resultado, tuple) else resultado
    return [x["tipo"] for x in violaciones if x["tipo"].startswith("RETURN")]


def validar(resultado_esperado):
    return tipos_return(v.validate("### TC01 — x\n\n**Resultado esperado:** %s\n" % resultado_esperado))


class ResultadoEsperadoTest(unittest.TestCase):
    def test_return_numerico_y_excepcion_nativa(self):
        self.assertEqual(validar("`RETURN 0`"), [])
        self.assertEqual(validar("`Msg 247, Level 16, State 1`"), [])

    def test_no_ejecutado_con_razon(self):
        self.assertEqual(validar("`No ejecutado — supuesto_controlado: sin dato alcanzable`"), [])

    def test_no_ejecutado_sin_razon_se_rechaza(self):
        self.assertEqual(validar("`No ejecutado — supuesto_controlado:`"), ["RETURN_AUSENTE"])

    def test_texto_libre_se_rechaza(self):
        self.assertEqual(validar("texto libre"), ["RETURN_AUSENTE"])


class PreEsperaVacioTest(unittest.TestCase):
    def test_espera_vacio_va_a_no_data(self):
        queries, no_data, pendientes = v.build_discovery_queries(DOC)
        self.assertEqual({q["alias"] for q in queries}, {"TC01_pre", "TC03_pre"})
        self.assertEqual(no_data, [{"tc_id": "TC02", "motivo": "espera_vacio"}])
        self.assertEqual(pendientes, [])

    def test_espera_filas_sigue_siendo_consulta_verificable(self):
        queries, _, _ = v.build_discovery_queries(DOC)
        self.assertTrue(any(q["alias"] == "TC01_pre" for q in queries))

    def test_la_anotacion_no_se_confunde_con_otro_comentario(self):
        doc = DOC.replace("-- Espera: vacio", "-- Condicion: la fila no existe (vacio)")
        _, no_data, _ = v.build_discovery_queries(doc)
        self.assertEqual(no_data, [])


class EntornoTest(unittest.TestCase):
    def test_dotenv_es_opcional(self):
        self.assertTrue(callable(v._ensure_sybase_env_from_root_env))

    def test_subprocesos_en_utf8(self):
        self.assertEqual(v._ENV_UTF8.get("PYTHONUTF8"), "1")


if __name__ == "__main__":
    unittest.main()
