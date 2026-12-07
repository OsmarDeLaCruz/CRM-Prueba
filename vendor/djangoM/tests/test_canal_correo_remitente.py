"""djangom.canal_correo: el remitente sale del MIME (Anymail) y la autenticación la calcula Resend sobre su `from`. Si no son la
misma dirección, el `pass` habla de otro: va a revisión con motivo propio. Las formas raras del `From` son diferencias reales
entre parsers, medidas contra Anymail; lo que Resend reportaría con ellas no se ha probado contra Resend real."""

from djangom import acciones
from djangom.bandeja.models import Conversacion
from djangom.canal_correo import cabeceras
from djangom.canal_correo.models import CorreoIgnorado, MotivoIgnorado
from djangom.contactos.models import Contacto
from tests.canal_correo_base import PROPIA, BaseCorreo

CLIENTE = "ana@cliente.test"
PASA = {"spf": "pass", "dkim": "pass", "dmarc": "pass"}


def crudo(de: str) -> bytes:
    """El `From` tal cual: `EmailMessage` rechaza o reescribe justo las formas que importan."""
    return f"From: {de}\r\nTo: {PROPIA}\r\nSubject: Saldo\r\nMessage-ID: <1@malo.test>\r\n\r\nQuiero mi saldo\r\n".encode()


class RemitenteTests(BaseCorreo):
    def setUp(self):
        super().setUp()
        self.contacto = Contacto.objects.create(nombre="Ana Cliente", correo=CLIENTE)

    def revision(self, direccion=CLIENTE):
        conversacion = self.ultimo().conversacion
        self.assertEqual(conversacion.identidad.id_externo, f"sin-autenticar:{direccion}")
        self.assertIsNone(conversacion.identidad.contacto)
        with self.captureOnCommitCallbacks(execute=True):
            salida = acciones.ejecutar("canal_correo.por_revisar", self.ana, {"id": self.correo.pk}).salida
        return next(f for f in salida["conversaciones"] if f["id"] == conversacion.pk)["revision"]

    def test_un_nombre_con_forma_de_direccion_no_se_hace_pasar_por_el_cliente(self):
        """Anymail lee «ana@cliente.test <x@malo.test>» como ana; DMARC pasa para malo.test.
        Con CPython 3.13.18 (el del CI; aquí 3.13.13 lo lee como ana) ese `From` ni se lee: queda ignorado por
        remitente inválido. Las dos salidas son seguras; lo que no puede pasar es que se ligue al cliente."""
        self.recibir(crudo(f"{CLIENTE} <x@malo.test>"), datos={"from": "x@malo.test", "authentication": PASA})
        self.assertFalse(Conversacion.objects.filter(identidad__contacto=self.contacto).exists())
        if self.ultimo() is None:
            self.assertTrue(CorreoIgnorado.objects.filter(motivo=MotivoIgnorado.REMITENTE_INVALIDO).exists())
            return
        revision = self.revision()
        self.assertEqual(revision["motivo"], cabeceras.REMITENTE_DISTINTO)
        self.assertEqual(revision["detalle"], cabeceras.MOTIVOS_SIN_AUTENTICAR[cabeceras.REMITENTE_DISTINTO])
        self.assertEqual(revision["autenticacion"], {**PASA, cabeceras.REMITENTE_DISTINTO: "x@malo.test"})

    def test_parte_local_entre_comillas_con_arroba(self):
        """Quien corte en la primera arroba autentica malo.test; el MIME dice cliente.test."""
        direccion = '"x@malo.test"@cliente.test'
        self.recibir(crudo(direccion), datos={"from": "x@malo.test", "authentication": PASA})
        self.assertEqual(self.revision(direccion)["motivo"], cabeceras.REMITENTE_DISTINTO)
        self.assertFalse(Conversacion.objects.filter(bandeja=self.correo, identidad__id_externo=direccion).exists())

    def test_el_mime_es_del_cliente_y_resend_autentico_a_otro(self):
        self.recibir(de=CLIENTE, datos={"from": "x@malo.test", "authentication": PASA})
        self.assertEqual(self.revision()["motivo"], cabeceras.REMITENTE_DISTINTO)

    def test_campo_ausente_o_ilegible_es_sin_autenticar(self):
        casos = {"ausente": {}, "nulo": {"from": None}, "vacío": {"from": ""}, "dos": {"from": f"{CLIENTE}, x@malo.test"}}
        for n, (nombre, datos) in enumerate(casos.items()):
            with self.subTest(nombre):
                self.recibir(de=CLIENTE, message_id=f"<a{n}@c.test>", sin_from="from" not in datos,
                             datos={"authentication": PASA, **datos})  # fmt: skip
                self.assertEqual(self.revision()["motivo"], cabeceras.REMITENTE_DISTINTO)

    def test_la_misma_direccion_escrita_distinto_pasa(self):
        for n, de_resend in enumerate((CLIENTE, f"Ana Cliente <{CLIENTE}>", "ANA@Cliente.Test")):
            with self.subTest(de_resend):
                self.recibir(de=f"Ana <{CLIENTE}>", message_id=f"<b{n}@c.test>", asunto=f"Tema {n}",
                             datos={"from": de_resend, "authentication": PASA})  # fmt: skip
                identidad = self.ultimo().conversacion.identidad
                self.assertEqual((identidad.id_externo, identidad.contacto), (CLIENTE, self.contacto))

    def test_dmarc_fallido_conserva_su_motivo(self):
        falla = {"dmarc": "fail", "dkim": "fail"}
        self.recibir(de=CLIENTE, datos={"from": "x@malo.test", "authentication": falla})
        revision = self.revision()
        self.assertEqual((revision["motivo"], revision["autenticacion"]), (cabeceras.DMARC_FALLIDO, falla))
