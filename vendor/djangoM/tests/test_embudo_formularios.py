"""djangom.embudo.formularios: el formulario solo ofrece personas de contacto de un contacto que el usuario puede ver.

Inspección del 2026-10-17: con el id de un contacto ajeno en lo enviado, el formulario ofrecía sus personas de contacto
(nombre y puesto) aunque el campo contacto lo rechazara; y un id de 23 dígitos llegaba como entero a la consulta.
"""

from django.test import override_settings

from djangom.contactos import servicios as contactos
from djangom.embudo.formularios import OportunidadForm
from tests.embudo_base import AJUSTES, Base


class PersonaDeContactoTest(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        contactos.agregar_persona(cls.cliente, cls.jefe, {"nombre": "Laura Méndez", "puesto": "Compras"})

    def test_contacto_visible_ofrece_sus_personas(self):
        form = OportunidadForm(data={"contacto": str(self.cliente.pk)}, usuario=self.jefe)
        self.assertIn("persona", form.fields)

    def test_contacto_ajeno_no_ofrece_sus_personas(self):
        with override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True}):
            form = OportunidadForm(data={"contacto": str(self.cliente.pk)}, usuario=self.vendedor)
        self.assertNotIn("persona", form.fields)

    def test_id_enorme_no_llega_a_la_base(self):
        form = OportunidadForm(data={"contacto": "9" * 23}, usuario=self.jefe)
        self.assertNotIn("persona", form.fields)
