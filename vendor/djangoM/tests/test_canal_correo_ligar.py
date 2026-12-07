"""`canal_correo.ligar_conversacion`, consejo del 2026-11-06: una persona liga lo que ve, pero el `From` no estaba autenticado y
quien falsifica escribe la misma dirección. Ligar vale para esa conversación y nada más: la identidad en revisión sigue aparte
de la real, y el correo autenticado que llegue después no hereda contacto ni conversación del falso, ni revienta."""

from unittest import mock

from djangom import acciones
from djangom.bandeja import puente_bot
from djangom.bandeja.models import Bandeja, Conversacion, IdentidadDeCanal, Mensaje
from djangom.canal_correo import cabeceras, servicios
from djangom.canal_correo.models import CorreoIgnorado, MotivoIgnorado
from djangom.contactos.models import Contacto
from tests.test_canal_correo_autenticacion import CLIENTE, PASA, SIN_DMARC, SIN_REVISION, Base, con


class LigarSinHeredarTests(Base):
    def setUp(self):
        super().setUp()
        self.ajeno = Contacto.objects.create(nombre="Otra Persona", correo="otra@cliente.test")
        self.recibir(de=f"Ana <{CLIENTE}>", message_id="<falso@c.test>", asunto="Dudas", texto="Soy otra", **con(SIN_DMARC))
        self.falsa = self.revision()

    def real(self):
        return IdentidadDeCanal.objects.filter(bandeja=self.correo, id_externo=CLIENTE).first()

    def autenticado(self, **de_mime):
        self.recibir(de=f"Ana <{CLIENTE}>", **{"message_id": "<real@c.test>", "asunto": "Otra cosa", **de_mime}, **con(PASA))
        return self.ultimo()

    def test_la_identidad_en_revision_sigue_separada_y_sin_contacto(self):
        self.ligar(self.falsa, self.ajeno)
        en_revision = IdentidadDeCanal.objects.get(bandeja=self.correo, id_externo=SIN_REVISION)
        self.assertIsNone(en_revision.contacto)
        self.assertIsNone(self.real())
        self.recibir(de=CLIENTE, message_id="<falso2@c.test>", asunto="Dudas", **con(SIN_DMARC))
        mensaje = self.ultimo()
        self.assertEqual(mensaje.conversacion.identidad, en_revision)
        self.assertNotEqual(mensaje.conversacion_id, self.falsa.pk)

    def test_el_autenticado_no_hereda_el_contacto_que_se_le_puso_al_falso(self):
        self.ligar(self.falsa, self.ajeno)
        identidad = self.autenticado().conversacion.identidad
        self.assertEqual((identidad.id_externo, identidad.contacto), (CLIENTE, self.contacto))

    def test_sin_contacto_propio_se_queda_sin_contacto(self):
        Contacto.objects.filter(pk=self.contacto.pk).update(correo="ana@otro.test")
        self.ligar(self.falsa, self.ajeno)
        self.assertIsNone(self.autenticado().conversacion.identidad.contacto)

    def test_el_autenticado_no_entra_a_la_conversacion_del_falso(self):
        self.ligar(self.falsa, self.ajeno)
        casos = (
            {"message_id": "<real1@c.test>", "asunto": "Re: Dudas", "cabeceras": {"In-Reply-To": "<falso@c.test>"}},
            {"message_id": "<real2@c.test>", "asunto": "Re: Dudas"},
        )  # fmt: skip
        for de_mime in casos:
            with self.subTest(de_mime=de_mime):
                mensaje = self.autenticado(**de_mime)
                self.assertNotEqual(mensaje.conversacion_id, self.falsa.pk)
                self.assertEqual(mensaje.conversacion.identidad.id_externo, CLIENTE)
        self.assertEqual(Mensaje.objects.filter(conversacion=self.falsa).count(), 1)

    def test_la_identidad_real_ya_ligada_al_mismo_contacto_no_recibe_la_conversacion(self):
        real = IdentidadDeCanal.objects.create(bandeja=self.correo, id_externo=CLIENTE, correo=CLIENTE, contacto=self.contacto)
        self.ligar(self.falsa)
        self.falsa.refresh_from_db()
        self.assertNotEqual(self.falsa.identidad, real)
        self.assertEqual(self.falsa.identidad.contacto, self.contacto)
        self.assertFalse(Conversacion.objects.filter(identidad=real).exists())

    def test_la_direccion_de_otro_contacto_es_rechazo_y_el_autenticado_sigue_llegando(self):
        real = IdentidadDeCanal.objects.create(bandeja=self.correo, id_externo=CLIENTE, correo=CLIENTE, contacto=self.contacto)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "otro contacto"):
            self.ligar(self.falsa, self.ajeno)
        self.assertEqual(self.autenticado().conversacion.identidad, real)
        self.assertEqual(self.revision().pk, self.falsa.pk)

    def test_otra_conversacion_ligada_a_otro_contacto_tambien_es_rechazo(self):
        """Consejo del 2026-11-06: quien liga la segunda se entera de que otra persona ya decidió distinto para esa dirección."""
        self.ligar(self.falsa, self.contacto)
        self.recibir(de=f"Ana <{CLIENTE}>", message_id="<falso2@c.test>", asunto="Otra", texto="Soy otra", **con(SIN_DMARC))
        segunda = self.revision()
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "otro contacto"):
            self.ligar(segunda, self.ajeno)
        self.ligar(segunda, self.contacto)
        segunda.refresh_from_db()
        self.assertEqual(segunda.identidad.contacto, self.contacto)

    def test_ligada_no_se_liga_otra_vez_ni_vuelve_a_revision(self):
        self.ligar(self.falsa, self.ajeno)
        self.falsa.refresh_from_db()
        self.assertIsNone(servicios.revision_de(self.falsa))
        self.assertEqual(self.por_revisar(), [])
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está en revisión"):
            self.ligar(self.falsa)

    def test_se_le_contesta_a_la_direccion_y_lleva_el_contacto(self):
        hecho = self.ligar(self.falsa, self.ajeno)
        self.assertEqual(hecho.salida["contacto"], self.ajeno.pk)
        self.ejecutar("bandeja.responder", {"id": self.falsa.pk, "texto": "Ya"}, via="mcp")
        self.assertEqual(self.resend.enviados[-1]["datos"]["to"], [CLIENTE])

    def test_el_bot_no_contesta_lo_ya_recibido_ni_se_queda_con_una_conversacion_muerta(self):
        """A esta conversación ya no entra nada, así que con el bot nadie la atendería: la sigue una persona."""
        Bandeja.objects.filter(pk=self.correo.pk).update(bot_id=1)
        with mock.patch.object(puente_bot, "bot_activo", return_value=True), mock.patch.object(puente_bot, "entregar") as entregar:
            self.assertFalse(self.ligar(self.falsa, self.ajeno).salida["con_bot"])
        entregar.assert_not_called()

    def test_la_cita_sigue_siendo_pista_para_quien_revisa(self):
        self.ligar(self.falsa, self.ajeno)
        self.recibir(de=CLIENTE, message_id="<falso3@c.test>", asunto="Re: Dudas", cabeceras={"In-Reply-To": "<falso@c.test>"},
                     **con(SIN_DMARC))  # fmt: skip
        self.assertEqual(servicios.revision_de(self.ultimo().conversacion)["cita_conversacion"], self.falsa.pk)

    def test_nadie_escoge_la_identidad_ligada(self):
        for escrita in (f"ligada:7:{CLIENTE}", '"ligada:7:ana"@cliente.test'):
            with self.subTest(escrita=escrita):
                self.assertFalse(cabeceras.es_ligada(cabeceras.normalizar_direccion(escrita)))


class DireccionLargaTests(Base):
    def test_sin_autenticar_que_no_cabe_no_colapsa_en_una_identidad_mutilada(self):
        for n in (1, 2):
            self.recibir(de="a" * 235 + f"{n}@cliente.test", message_id=f"<largo{n}@c.test>", **con(SIN_DMARC))
        self.assertFalse(IdentidadDeCanal.objects.filter(bandeja=self.correo, id_externo__startswith="sin-autenticar:a").exists())
        self.assertEqual(CorreoIgnorado.objects.filter(motivo=MotivoIgnorado.REMITENTE_INVALIDO).count(), 2)
