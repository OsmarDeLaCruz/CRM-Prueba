"""sembrar_demo y limpiar_demo: demo reiniciable y borrable por la marca extra.demo, con guarda de DEBUG.

T2-13, hatch-crm 053815c (sembrar_demo, limpiar_demo con conteo y --confirmar), fina (--reiniciar) y gardenia
(cargar_demo solo con DEBUG). La garantía que importa: una fila real idéntica a una demo sobrevive a limpiar_demo.
"""

import io

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from djangom.contactos.models import Contacto, Direccion
from djangom.despliegue import demo
from tests.app_prueba.models import Pedido, Seguimiento


def sembrador():
    cliente = Contacto.objects.create(nombre="Ferretería Ejemplo", rfc="XAXX010101000", extra=demo.marca(origen="x"))
    Direccion.objects.create(contacto=cliente, calle="Av. Uno", cp="44100")


AJUSTES = {
    "DEMO_SEMBRADORES": [sembrador],
    "DEMO_MODELOS": ["djangom_contactos.Contacto"],
    "AUTOMATIZACIONES_FLUJOS_AL_MIGRAR": False,
}


def correr(comando, *argumentos):
    salida = io.StringIO()
    call_command(comando, *argumentos, stdout=salida)
    return salida.getvalue()


@override_settings(DEBUG=True, DJANGOM=AJUSTES)
class DemoTests(TestCase):
    def test_fila_real_identica_sobrevive_a_limpiar(self):
        real = Contacto.objects.create(nombre="Ferretería Ejemplo", rfc="XAXX010101000", extra={"origen": "x"})
        Direccion.objects.create(contacto=real, calle="Av. Uno", cp="44100")
        texto = Contacto.objects.create(nombre="Ferretería Ejemplo", extra={"demo": "true"})
        falso = Contacto.objects.create(nombre="Ferretería Ejemplo", extra={"demo": False})
        correr("sembrar_demo")
        self.assertEqual(Contacto.objects.count(), 4)
        correr("limpiar_demo", "--confirmar")
        self.assertEqual(set(Contacto.objects.values_list("pk", flat=True)), {real.pk, texto.pk, falso.pk})
        self.assertEqual(Direccion.objects.get().contacto, real)

    def test_sin_confirmar_cuenta_con_cascadas_y_no_borra(self):
        correr("sembrar_demo")
        salida = correr("limpiar_demo")
        self.assertIn("djangom_contactos.Contacto: 1", salida)
        self.assertIn("djangom_contactos.Direccion: 1", salida)
        self.assertEqual(Contacto.objects.count(), 1)
        self.assertEqual(Direccion.objects.count(), 1)

    def test_no_duplica_y_reiniciar_deja_una_sola_demo(self):
        correr("sembrar_demo")
        self.assertIn("no se sembró nada", correr("sembrar_demo"))
        self.assertEqual(Contacto.objects.count(), 1)
        viejo = Contacto.objects.get().pk
        salida = correr("sembrar_demo", "--reiniciar")
        self.assertIn("Demo anterior borrada", salida)
        self.assertEqual(Contacto.objects.count(), 1)
        self.assertNotEqual(Contacto.objects.get().pk, viejo)

    def test_algo_real_que_protege_a_la_demo_detiene_todo(self):
        correr("sembrar_demo")
        Pedido.objects.create(folio="P-1", cliente=Contacto.objects.get())
        with self.assertRaisesMessage(CommandError, "No se borró nada"):
            correr("limpiar_demo", "--confirmar")
        with self.assertRaisesMessage(CommandError, "No se borró nada"):
            correr("sembrar_demo", "--reiniciar")
        self.assertEqual(Contacto.objects.count(), 1)
        self.assertEqual(Direccion.objects.count(), 1)

    def test_fila_real_en_la_cascada_detiene_todo(self):
        """Auditoría 2b: limpiar_demo borraba en cascada una fila real (con `extra` y sin la marca) colgada de la demo."""
        correr("sembrar_demo")
        cliente = Contacto.objects.get()
        real = Seguimiento.objects.create(contacto=cliente, nota="Llamada real", extra={"origen": "captura"})
        Seguimiento.objects.create(contacto=cliente, nota="De la demo", extra=demo.marca())
        with self.assertRaisesMessage(CommandError, "Llamada real"):
            correr("limpiar_demo", "--confirmar")
        with self.assertRaisesMessage(CommandError, "No se borró nada"):
            correr("sembrar_demo", "--reiniciar")
        self.assertTrue(Seguimiento.objects.filter(pk=real.pk).exists())
        self.assertEqual((Contacto.objects.count(), Direccion.objects.count(), Seguimiento.objects.count()), (1, 1, 2))
        real.extra = demo.marca()
        real.save()
        self.assertIn("app_prueba.Seguimiento: 2", correr("limpiar_demo", "--confirmar"))
        self.assertEqual((Contacto.objects.count(), Direccion.objects.count()), (0, 0))

    @override_settings(DEBUG=False)
    def test_sin_debug_no_siembra(self):
        with self.assertRaisesMessage(CommandError, "DEBUG=1"):
            correr("sembrar_demo")
        self.assertFalse(Contacto.objects.exists())

    @override_settings(DEBUG=False, DJANGOM={**AJUSTES, "DEMO_PERMITIDA": True})
    def test_preview_con_ajuste_explicito(self):
        correr("sembrar_demo")
        self.assertTrue(demo.hay_demo())

    @override_settings(DJANGOM={**AJUSTES, "DEMO_MODELOS": ["app_prueba.Pedido"]})
    def test_modelo_sin_extra_se_rechaza(self):
        with self.assertRaisesMessage(CommandError, "no tiene campo `extra`"):
            correr("limpiar_demo")

    @override_settings(DJANGOM={**AJUSTES, "DEMO_SEMBRADORES": []})
    def test_sin_sembradores_avisa(self):
        with self.assertRaisesMessage(CommandError, "DEMO_SEMBRADORES"):
            correr("sembrar_demo")

    @override_settings(DJANGOM={**AJUSTES, "DEMO_SEMBRADORES": ["tests.test_despliegue_demo.sembrador"]})
    def test_sembrador_por_ruta(self):
        correr("sembrar_demo")
        self.assertEqual(demo.conteos_marcados(), {"djangom_contactos.Contacto": 1})
