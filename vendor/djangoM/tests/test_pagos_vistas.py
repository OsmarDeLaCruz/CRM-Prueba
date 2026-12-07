"""Vistas de djangom.pagos: bandeja (página, htmx, JSON y Excel), registrar cobro con vista previa, recibo, reversos,
aplicar anticipo, permisos y los enganches en la venta, el listado de ventas y el contacto."""

import re
import uuid
from datetime import date

from django.urls import reverse

from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from tests.busqueda_base import BusquedaNormalizada

from .pagos_base import FETCH, HTMX, Base, D


class VistasTest(Base):
    def setUp(self):
        self.a = self.pedido_de(20, date(2026, 1, 5), 30)  # 1000, vencido
        self.b = self.pedido_de(10)  # 500, por vencer hoy

    def test_bandeja_pagina_htmx_json_y_excel(self):
        self.client.force_login(self.lector)
        url = reverse("djangom_pagos:bandeja")
        r = self.client.get(url)
        self.assertContains(r, "$1,500.00")
        self.assertContains(r, self.a.folio_pedido)
        self.assertNotContains(r, "Registrar cobro")  # lector no cobra
        r = self.client.get(url, **HTMX)
        self.assertTemplateUsed(r, "djangom/pagos/_bandeja.html")
        self.assertTemplateNotUsed(r, "djangom/pagos/bandeja.html")
        datos = self.client.get(url, {"vencimiento": "vencidos"}, **FETCH).json()
        self.assertEqual([x["id"] for x in datos["resultados"]], [self.a.pk])
        self.assertEqual(datos["saldo"], "1000.00")
        datos = self.client.get(url, {"periodo": "rango", "desde": "2026-01-01", "hasta": "2026-01-31"}, **FETCH).json()
        self.assertEqual(datos["total"], 1)
        r = self.client.get(reverse("djangom_pagos:exportar"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])

    def test_permisos(self):
        self.client.force_login(self.vendedor)  # sin módulo pagos
        self.assertEqual(self.client.get(reverse("djangom_pagos:bandeja")).status_code, 403)
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(reverse("djangom_pagos:cobrar")).status_code, 403)
        recibo = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")])
        r = self.client.post(reverse("djangom_pagos:revertir_fila", args=[recibo[0].pk]), {"motivo": "x"})
        self.assertEqual(r.status_code, 403)
        self.client.force_login(self.cobrador)
        r = self.client.post(reverse("djangom_pagos:revertir_fila", args=[recibo[0].pk]), {"motivo": "x"})
        self.assertEqual(r.status_code, 403)

    def test_registrar_cobro_con_vista_previa(self):
        self.client.force_login(self.cobrador)
        url = reverse("djangom_pagos:cobrar")
        self.assertContains(self.client.get(url), self.cliente.nombre)
        r = self.client.get(url, {"cliente": self.cliente.pk, "venta": self.b.pk})
        self.assertContains(r, 'value="500.00"')
        datos = {"cliente": self.cliente.pk, "monto": "1200", "fecha": date.today().isoformat(), "forma_pago": "03",
                 "moneda": "MXN", "tipo_cambio": "1", "grupo": "6f1c0a52-8f3e-4c3a-9d55-0a8a1b2c3d4e"}  # fmt: skip
        r = self.client.post(reverse("djangom_pagos:previa"), datos)
        self.assertContains(r, "Así se reparte $1,200.00")
        self.assertEqual(Pago.objects.count(), 0)
        previa = self.client.post(reverse("djangom_pagos:previa"), datos, **FETCH).json()
        self.assertEqual(
            [(f["id"], f["monto"]) for f in previa["filas"]], [(self.a.pk, "1000.00"), (self.b.pk, "200.00")]
        )
        r = self.client.post(url, {**datos, f"aplicar-{self.b.pk}": "600", "accion": "registrar"})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "solo debe $500.00", status_code=422)
        self.assertEqual(Pago.objects.count(), 0)
        r = self.client.post(url, {**datos, "accion": "registrar"})
        recibo = Pago.objects.first()
        self.assertRedirects(r, reverse("djangom_pagos:recibo", args=[recibo.grupo]), fetch_redirect_response=False)
        self.assertEqual(pagos.saldo_de(self.b), D("300"))
        self.client.post(url, {**datos, "accion": "registrar"})  # doble clic: mismo grupo
        self.assertEqual(Pago.objects.count(), 2)
        r = self.client.get(reverse("djangom_pagos:recibo", args=[recibo.grupo]))
        self.assertContains(r, "Recibo REC-00001")
        self.assertContains(r, "MIL DOSCIENTOS PESOS")

    def test_revertir_y_aplicar_desde_el_recibo(self):
        anticipo = pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)[0]
        self.client.force_login(self.cobrador)
        r = self.client.get(reverse("djangom_pagos:recibo", args=[anticipo.grupo]))
        self.assertContains(r, "Aplicar el anticipo")
        self.assertContains(r, 'name="grupo"')
        datos = {"documento": self.b.pk, "monto": "200", "grupo": str(uuid.uuid4())}
        for _ in range(2):  # el doble envío del mismo formulario aplica una vez (consejo 2026-10-16, bloqueo 2)
            r = self.client.post(reverse("djangom_pagos:aplicar", args=[anticipo.pk]), datos, **FETCH)
            self.assertTrue(r.json()["ok"], r.json())
        self.assertEqual(pagos.saldo_de(self.b), D("300"))
        self.client.force_login(self.tesorero)
        r = self.client.post(reverse("djangom_pagos:revertir_recibo", args=[anticipo.grupo]), {"motivo": "x"}, **FETCH)
        self.assertFalse(r.json()["ok"])
        self.assertIn("revierte primero", r.json()["error"])
        aplicacion = Pago.objects.get(venta=self.b)
        r = self.client.post(reverse("djangom_pagos:revertir_fila", args=[aplicacion.pk]), {"motivo": "Error"}, **FETCH)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(pagos.saldo_de(self.b), D("500"))

    def test_enganches_en_venta_listado_y_contacto(self):
        pagos.registrar_cobro(self.cliente, "1000", documentos=[(self.a, "1000")])
        self.client.force_login(self.cobrador)
        r = self.client.get(reverse("djangom_ventas:detalle", args=[self.b.pk]))
        self.assertContains(r, "Cobros")
        self.assertContains(r, "saldo $500.00")
        r = self.client.get(reverse("djangom_ventas:listado"), {"extra": "con_saldo"}, **FETCH)
        self.assertEqual([v["id"] for v in r.json()["resultados"]], [self.b.pk])
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "cuenta"})
        self.assertContains(r, "Por cobrar (MXN)")
        self.assertContains(r, "REC-00001")


class ReenvioTest(Base):
    """Consejo final 2026-10-16, bloqueos 2 y 4: el reenvío del formulario que liquidó el documento responde con el
    recibo de la primera vez (antes, 400 o 422 porque el documento ya no está en pendientes), y cada formulario de
    aplicar del recibo lleva su propio grupo."""

    def setUp(self):
        self.a = self.pedido_de(20)  # 1000
        self.b = self.pedido_de(10)  # 500

    def test_reenvio_de_aplicar_que_liquido(self):
        anticipo = pagos.registrar_cobro(self.cliente, "800", documentos=[], anticipo=True)[0]
        self.client.force_login(self.cobrador)
        datos = {"documento": self.b.pk, "monto": "500", "grupo": str(uuid.uuid4())}
        url = reverse("djangom_pagos:aplicar", args=[anticipo.pk])
        primero = self.client.post(url, datos, **FETCH).json()
        segundo = self.client.post(url, datos, **FETCH)
        self.assertEqual(segundo.status_code, 200, segundo.content)
        self.assertEqual(segundo.json()["url"], primero["url"])
        self.assertEqual(pagos.disponible_de(anticipo), D("300"))
        otro = self.client.post(url, {**datos, "documento": self.a.pk}, **FETCH)
        self.assertFalse(otro.json()["ok"])
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))

    def test_reenvio_del_cobro_que_liquido(self):
        self.client.force_login(self.cobrador)
        datos = {"cliente": self.cliente.pk, "monto": "1500", "fecha": date.today().isoformat(), "forma_pago": "03",
                 "moneda": "MXN", "tipo_cambio": "1", "grupo": str(uuid.uuid4()), "accion": "registrar"}  # fmt: skip
        url = reverse("djangom_pagos:cobrar")
        primero = self.client.post(url, datos)
        segundo = self.client.post(url, datos)
        self.assertEqual(segundo.status_code, 302)
        self.assertEqual(segundo["Location"], primero["Location"])
        self.assertEqual(Pago.objects.count(), 2)

    def test_cada_formulario_de_aplicar_lleva_su_grupo(self):
        anticipo = pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)[0]
        Pago.objects.create(folio=anticipo.folio, grupo=anticipo.grupo, direccion=anticipo.direccion,
                            tipo=Tipo.ANTICIPO, contacto=self.cliente, monto=D("100"))  # fmt: skip
        self.client.force_login(self.cobrador)
        r = self.client.get(reverse("djangom_pagos:recibo", args=[anticipo.grupo]))
        grupos = re.findall(r'name="grupo" value="([^"]+)"', r.content.decode())
        self.assertEqual(len(grupos), 2)
        self.assertEqual(len(set(grupos)), 2)


class BusquedaNormalizadaTest(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: la búsqueda de la bandeja de cobranza recalculaba folios y datos del cliente sin
    acentos en cada venta. La fuente de ventas busca ahora en Venta.busqueda y «cliente__busqueda_fiscal»."""

    def test_mismos_resultados_y_sin_calculo_por_fila(self):
        from djangom.pagos.fuentes import fuente_ventas
        from djangom.texto import buscar
        from djangom.ventas.models import Venta

        uno = self.pedido_de(1)
        dos = self.pedido_de(2, cliente=self.otro_cliente)
        antes = ["folio", "folio_pedido", "cliente__nombre", "cliente__nombre_comercial", "cliente__rfc"]
        campos = list(fuente_ventas().busqueda)
        consultas = [uno.folio_pedido, dos.folio, "CLIENTE dos", f"{dos.folio_pedido} industrial", "industrial"]
        self.assertMismosResultados(Venta.objects.all(), antes, campos, consultas)
        self.assertSinCalculoPorFila(buscar(Venta.objects.all(), "cliente dos", campos))
        self.client.force_login(self.cobrador)
        r = self.client.get(reverse("djangom_pagos:bandeja"), {"q": "cliente DOS"})
        self.assertContains(r, dos.folio_pedido)
        self.assertNotContains(r, uno.folio_pedido)

    def test_no_encuentra_por_correo_ni_razon_social_del_cliente(self):
        """Consejo 2026-10-31: con «cliente__busqueda» la bandeja buscaba también en el correo y la razón social del
        cliente, que la lista no muestra (se adivinaba un correo por los resultados). Ahora «cliente__busqueda_fiscal»:
        nombre, comercial y RFC."""
        from djangom.contactos.models import Contacto

        uno = self.pedido_de(1)
        cliente = Contacto.objects.get(pk=self.cliente.pk)
        cliente.correo, cliente.razon_social, cliente.rfc = (
            "buzon.oculto@cliente.test",
            "Razonada Oculta SA",
            "ROC010101AB1",
        )
        cliente.save()
        self.client.force_login(self.cobrador)
        for q, encuentra in (("buzon.oculto", False), ("Razonada Oculta", False), ("roc010101ab1", True)):
            r = self.client.get(reverse("djangom_pagos:bandeja"), {"q": q})
            (self.assertContains if encuentra else self.assertNotContains)(r, uno.folio_pedido)
