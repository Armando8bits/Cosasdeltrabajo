"""Adaptador JDBC del discovery. Herméticos: la conexión se simula, nunca se toca Sybase."""
import contextlib
import io
import sys
import types
import unittest
from unittest import mock

import discover_data as dd


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._filas = []

    def execute(self, sql):
        if self.conn.falla_sql:
            raise RuntimeError(self.conn.falla_sql)
        if sql.strip().lower() == "select db_name()":
            self.description = [("db_name",)]
            self._filas = [(self.conn.base_activa,)]
        else:
            self.description = self.conn.columnas
            self._filas = self.conn.filas

    def fetchone(self):
        return self._filas[0] if self._filas else None

    def fetchall(self):
        return list(self._filas)

    def close(self):
        pass


class Jconn:
    def __init__(self, conn):
        self.conn = conn

    def setCatalog(self, base):
        if self.conn.falla_catalogo:
            raise RuntimeError(self.conn.falla_catalogo)
        self.conn.catalogo = base
        if self.conn.cambia_base:
            self.conn.base_activa = base


class ConexionFalsa:
    def __init__(self, base_activa="db_envfile", cambia_base=True, falla_catalogo=None, falla_sql=None):
        self.base_activa = base_activa
        self.cambia_base = cambia_base
        self.falla_catalogo = falla_catalogo
        self.falla_sql = falla_sql
        self.catalogo = None
        self.cerrada = False
        self.columnas = [("valor",), ("fch",)]
        self.filas = []
        self.jconn = Jconn(self)

    def cursor(self):
        return Cursor(self)

    def close(self):
        self.cerrada = True


def con_conexion(falsa):
    """Parchea config.coneccion.get_connection para devolver `falsa`."""
    modulo = types.ModuleType("config.coneccion")
    modulo.get_connection = lambda: falsa
    paquete = types.ModuleType("config")
    paquete.coneccion = modulo
    return mock.patch.dict(sys.modules, {"config": paquete, "config.coneccion": modulo})


def conectar(base, falsa):
    adaptador = dd.ConexionJdbc("srv", "usr", "pwd", base)
    with con_conexion(falsa), contextlib.redirect_stdout(io.StringIO()) as salida:
        ok = adaptador.connect()
    return adaptador, ok, salida.getvalue()


class ConexionJdbcTest(unittest.TestCase):
    def test_fija_la_base_pedida_y_la_verifica(self):
        falsa = ConexionFalsa(base_activa="db_envfile")
        adaptador, ok, _ = conectar("db_biz_servicios", falsa)
        self.assertTrue(ok)
        self.assertEqual(falsa.catalogo, "db_biz_servicios")
        self.assertFalse(falsa.cerrada)

    def test_compara_sin_distinguir_mayusculas(self):
        falsa = ConexionFalsa(base_activa="DB_BIZ_SERVICIOS", cambia_base=False)
        _, ok, _ = conectar("db_biz_servicios", falsa)
        self.assertTrue(ok)

    def test_base_distinta_falla_cerrada(self):
        falsa = ConexionFalsa(base_activa="otra_base", cambia_base=False)
        adaptador, ok, salida = conectar("db_biz_servicios", falsa)
        self.assertFalse(ok)
        self.assertTrue(falsa.cerrada)
        self.assertIsNone(adaptador._conn)
        self.assertIn("db_biz_servicios", salida)
        self.assertIn("otra_base", salida)

    def test_setcatalog_con_error_falla_cerrada(self):
        falsa = ConexionFalsa(falla_catalogo="sin permiso en la base")
        adaptador, ok, salida = conectar("db_biz_servicios", falsa)
        self.assertFalse(ok)
        self.assertTrue(falsa.cerrada)
        self.assertIn("sin permiso", salida)

    def test_get_connection_con_error_falla_cerrada(self):
        modulo = types.ModuleType("config.coneccion")

        def get_connection():
            raise EnvironmentError("faltan variables")

        modulo.get_connection = get_connection
        paquete = types.ModuleType("config")
        paquete.coneccion = modulo
        adaptador = dd.ConexionJdbc("s", "u", "p", "db_x")
        with mock.patch.dict(sys.modules, {"config": paquete, "config.coneccion": modulo}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(adaptador.connect())

    def test_execute_query_normaliza_tipos(self):
        falsa = ConexionFalsa()
        adaptador, ok, _ = conectar("db_x", falsa)
        self.assertTrue(ok)
        import datetime
        import decimal
        falsa.filas = [(decimal.Decimal("25.00"), datetime.datetime(2026, 12, 8))]
        filas = adaptador.execute_query("SELECT valor, fch FROM t")
        self.assertEqual(filas, [{"valor": "25.00", "fch": "2026-12-08 00:00:00"}])

    def test_execute_query_sin_filas_devuelve_lista_vacia(self):
        falsa = ConexionFalsa()
        adaptador, _, _ = conectar("db_x", falsa)
        self.assertEqual(adaptador.execute_query("SELECT valor, fch FROM t"), [])

    def test_error_del_motor_se_devuelve_como_error(self):
        falsa = ConexionFalsa()
        adaptador, _, _ = conectar("db_x", falsa)
        falsa.falla_sql = "Invalid column name 'zzz'"
        filas = adaptador.execute_query("SELECT zzz FROM t")
        self.assertIn("_error", filas[0])
        self.assertIn("Invalid column name", filas[0]["_error"])

    def test_sin_conexion_devuelve_error(self):
        adaptador = dd.ConexionJdbc("s", "u", "p", "db_x")
        self.assertEqual(adaptador.execute_query("SELECT 1")[0]["_error"], "JDBC connection not available")

    def test_close_es_idempotente(self):
        falsa = ConexionFalsa()
        adaptador, _, _ = conectar("db_x", falsa)
        adaptador.close()
        adaptador.close()
        self.assertTrue(falsa.cerrada)


class ImportacionTest(unittest.TestCase):
    def test_modulo_importa_y_expone_un_adaptador(self):
        self.assertTrue(hasattr(dd, "SybaseTsqlConnection"))
        for nombre in ("connect", "execute_query", "close"):
            self.assertTrue(callable(getattr(dd.SybaseTsqlConnection, nombre)))

    def test_sin_fcntl_se_usa_el_adaptador_jdbc(self):
        import importlib
        sin_wrapper = {"sybase_tsql_wrapper": None}
        with mock.patch.dict(sys.modules, sin_wrapper):
            recargado = importlib.reload(dd)
            self.assertIs(recargado.SybaseTsqlConnection, recargado.ConexionJdbc)
        importlib.reload(dd)


if __name__ == "__main__":
    unittest.main()
