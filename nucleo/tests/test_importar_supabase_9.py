"""Importación desde Supabase, bloque 9: ligar lo que quedó sin usuario con las cuentas que ya existen."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from djangom.actividades.models import Actividad
from djangom.auditoria.models import Registro
from djangom.compras.models import OrdenCompra
from djangom.contactos.models import Contacto

from abasto.models import SolicitudCompra
from almacen.models import Apartado
from comercial.models import Cotizacion
from finanzas.models import Comision, CostoVenta
from nucleo.models import FichaUsuario
from nucleo.tests.test_importar_supabase_3 import COE, VEND
from nucleo.tests.test_importar_supabase_7 import FILAS as FILAS_7
from operacion.models import OrdenTrabajo, Remision

User = get_user_model()

FILAS = {
    **FILAS_7,
    "profiles": [
        {"id": VEND, "email": "Vende@Prueba.mx", "nombre_completo": "Vendedor Uno", "rol": "ventas", "telefono": "3312345678"},
        {"id": "99999999-0000-0000-0000-000000000001", "email": "almacen@coebsa.com", "nombre_completo": "Almacén Uno", "rol": "almacen"},
    ],
    "usuario_empresa": [{"usuario_id": "99999999-0000-0000-0000-000000000001", "razon_social_id": COE, "puede_mover": True}],
}


class ImportarBloque9(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)
        self.importar("6", fallar=False)   # la comisión no puede entrar sin la cuenta del vendedor
        self.importar("7", fallar=False)

    def importar(self, bloque, *extra, fallar=True):
        salida = StringIO()
        try:
            call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, *extra, stdout=salida)
        except Exception:
            if fallar:
                raise
        return salida.getvalue()

    def test_sin_cuentas_queda_vacio_y_avisa_a_quien_falta(self):
        self.assertIsNone(Cotizacion.objects.get(folio="38601").venta.vendedor)
        salida = self.importar("9")
        self.assertIn("Sin cuenta de ahora: Vende@Prueba.mx", salida)
        self.assertIn("almacen@coebsa.com", salida)

    def test_con_la_cuenta_se_liga_lo_que_estaba_vacio(self):
        vende = User.objects.create_user("vende", "vende@prueba.mx", "x")  # el correo difiere en mayúsculas: se encuentra igual
        self.importar("9")
        self.assertEqual(Cotizacion.objects.get(folio="38601").venta.vendedor, vende)
        self.assertEqual(Cotizacion.objects.get(folio="38601").venta.creado_por, vende)
        self.assertEqual(OrdenTrabajo.objects.get(folio="COE-OT-2026-0004").vendedor, vende)
        self.assertEqual(Remision.objects.get(folio="COE-REM-1576").vendedor, vende)
        self.assertEqual(CostoVenta.objects.get(documento_folio="38604-V2").vendedor, vende)
        self.assertEqual(SolicitudCompra.objects.get(folio="COE-SC-2026-0019").solicitante, vende)
        self.assertEqual(OrdenCompra.objects.get(folio="COE-OC-15559").creado_por, vende)
        self.assertEqual(OrdenCompra.objects.get(folio="COE-OC-15559").coebsa.primera_firma, vende)
        self.assertEqual(OrdenCompra.objects.get(folio="COE-OC-15559").coebsa.autorizada_por, vende)
        self.assertEqual(Apartado.objects.filter(creado_por=vende).count(), 4)
        self.assertEqual(Actividad.objects.get().responsable, vende)
        self.assertEqual(Registro.objects.get(origen="ajuste_manual").usuario, vende)
        self.assertEqual(Contacto.objects.get(nombre="Cliente Uno").responsable, None)  # su vendedor es otro perfil

    def test_el_responsable_del_cliente_se_liga_al_repetir_con_la_cuenta(self):
        FILAS_CLI = [json.loads(linea) for linea in (self.carpeta / "clientes.jsonl").read_text(encoding="utf-8").splitlines()]
        FILAS_CLI[0]["vendedor_id"] = VEND
        (self.carpeta / "clientes.jsonl").write_text("\n".join(json.dumps(f) for f in FILAS_CLI), encoding="utf-8")
        vende = User.objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("2")
        self.importar("9")
        self.assertEqual(Contacto.objects.get(nombre="Cliente Uno").responsable, vende)

    def test_no_pisa_una_cuenta_ya_puesta(self):
        vende = User.objects.create_user("vende", "vende@prueba.mx", "x")
        otro = User.objects.create_user("otro", "otro@prueba.mx", "x")
        Cotizacion.objects.get(folio="38601").venta.__class__.objects.filter(folio="COT-38601").update(vendedor=otro)
        self.importar("9")
        self.assertEqual(Cotizacion.objects.get(folio="38601").venta.vendedor, otro)
        self.assertEqual(Cotizacion.objects.get(folio="38602").venta.vendedor, vende)

    def test_la_comision_entra_cuando_ya_hay_cuenta(self):
        self.assertEqual(Comision.objects.count(), 0)
        User.objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("6")
        self.assertEqual(Comision.objects.count(), 1)

    def test_cuentas_inactivas_de_los_perfiles_solo_si_se_pide(self):
        self.importar("9")
        self.assertEqual(User.objects.count(), 0)
        Group.objects.get_or_create(name="Almacén")
        salida = self.importar("9", "--cuentas-de-supabase")
        self.assertEqual(User.objects.count(), 2)
        almacen = User.objects.get(email="almacen@coebsa.com")
        self.assertFalse(almacen.is_active)
        self.assertFalse(almacen.has_usable_password())
        self.assertEqual(list(almacen.groups.values_list("name", flat=True)), ["Almacén"])
        self.assertEqual(list(almacen.ficha_coebsa.razones.values_list("prefijo_folios", flat=True)), ["COE"])
        self.assertIn("Cuenta inactiva sin contraseña: almacen@coebsa.com", salida)
        self.assertEqual(Cotizacion.objects.get(folio="38601").venta.vendedor, User.objects.get(email="vende@prueba.mx"))
        self.assertEqual(FichaUsuario.objects.count(), 2)
        self.importar("9", "--cuentas-de-supabase")
        self.assertEqual(User.objects.count(), 2)  # repetirlo no duplica

    def test_se_puede_repetir(self):
        User.objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("9")
        antes = Registro.objects.count()
        self.importar("9")
        self.assertEqual(antes, Registro.objects.count())
