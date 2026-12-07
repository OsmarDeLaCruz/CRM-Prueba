"""Base de las pruebas de djangom.bandeja: un canal doble que firma con HMAC y recuerda lo que manda, y otro corto, sin
adjuntos, sin plantillas y con ventana, para probar que el núcleo le pregunta a `capacidades`. Los payloads tienen forma
inventada: ningún canal real se prueba aquí."""

import hashlib
import hmac
import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from djangom import permisos
from djangom.bandeja import canales
from djangom.bandeja.models import Bandeja, Conversacion, IdentidadDeCanal
from djangom.permisos import registro

User = get_user_model()
SECRETO = "secreto-de-prueba"
AJUSTES = {
    "BANDEJA_EN_LINEA": True,
    "BANDEJA_CREDENCIALES": {"doble": {"secreto": SECRETO}},
    "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"],
}


def normalizar_doble(payload) -> list:
    items = []
    for e in payload.get("entradas", []):
        adjuntos = tuple(canales.AdjuntoEntrante(**a) for a in e.pop("adjuntos", []))
        items.append(canales.EntranteNormalizado(adjuntos=adjuntos, **e))
    items.extend(canales.EstadoNormalizado(**e) for e in payload.get("estados", []))
    return items


class CanalDoble(canales.Canal):
    slug = "doble"
    nombre = "Doble"
    capacidades = canales.Capacidades(
        tipos={"texto": 100, "imagen": 2000, "documento": 2000}, plantillas=True, iniciar_conversacion=True,
        acuses_entrega=True, acuses_lectura=True, responder_a=True,
    )  # fmt: skip
    enviados: list = []
    guion: list = []
    archivos: dict = {}

    def verificar_webhook(self, request, bandeja):
        esperado = hmac.new(canales.credenciales_de(bandeja)["secreto"].encode(), request.body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(esperado, request.headers.get("X-Firma", ""))

    def id_evento(self, request, cuerpo):
        return json.loads(cuerpo).get("id_evento") or super().id_evento(request, cuerpo)

    def normalizar(self, payload, bandeja):
        if payload.get("explota"):
            raise RuntimeError("payload inesperado")
        return normalizar_doble(payload)

    def enviar(self, mensaje):
        paso = self.guion.pop(0) if self.guion else None
        if isinstance(paso, Exception):
            raise paso
        if paso is not None:
            return paso
        self.enviados.append(mensaje)
        return canales.ResultadoEnvio.enviado(f"ext-{mensaje.pk}")

    def descargar_adjunto(self, adjunto):
        contenido = self.archivos[adjunto.id_externo]
        if isinstance(contenido, Exception):
            raise contenido
        return contenido

    def ping(self, bandeja):
        return canales.Salud(True, "vivo")

    def plantillas(self, bandeja):
        return [{"nombre": "saludo"}]


class CanalCorto(CanalDoble):
    """Solo texto, sin plantillas ni iniciar, y con 2 horas de ventana."""

    slug = "corto"
    capacidades = canales.Capacidades(tipos={"texto": None}, ventana_horas=2)

    def verificar_webhook(self, request, bandeja):
        return True


class CanalConPlantilla(CanalCorto):
    slug = "con_plantilla"
    capacidades = canales.Capacidades(tipos={"texto": None}, ventana_horas=2, plantillas=True)


def firmar(cuerpo: bytes) -> str:
    return hmac.new(SECRETO.encode(), cuerpo, hashlib.sha256).hexdigest()


def entrante(id_externo="m1", identidad="persona-1", **campos) -> dict:
    return {"id_externo": id_externo, "id_identidad": identidad, "cuerpo": "Hola", **campos}


@override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("b_lector", "Lector", {"bandeja": "ver"})
        permisos.registrar_rol("b_agente", "Agente", {"bandeja": "editar", "contactos": "ver"})
        permisos.registrar_rol("b_jefe", "Jefe", {"bandeja": "administrar", "contactos": "ver"})
        for clase in (CanalDoble, CanalCorto, CanalConPlantilla):
            canales.registrar(clase)
            cls.addClassCleanup(canales.quitar, clase.slug)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefe = cls.usuario("jefe", "b_jefe")
        cls.ana = cls.usuario("ana", "b_agente")
        cls.beto = cls.usuario("beto", "b_agente")
        cls.lector = cls.usuario("lector", "b_lector")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")
        cls.bandeja = Bandeja.objects.create(nombre="Ventas", canal="doble", credencial="doble")
        cls.bandeja.agentes.add(cls.ana, cls.lector)
        cls.otra = Bandeja.objects.create(nombre="Soporte", canal="doble", credencial="doble")
        cls.otra.agentes.add(cls.beto)

    def setUp(self):
        CanalDoble.enviados = []
        CanalDoble.guion = []
        CanalDoble.archivos = {}
        self.addCleanup(lambda: setattr(CanalDoble, "guion", []))

    @staticmethod
    def usuario(nombre, rol):
        u = User.objects.create_user(nombre, password="x")
        permisos.asignar_rol(u, rol)
        return u

    def postear(self, *entradas, estados=(), bandeja=None, id_evento=None, firma=None, **extra):
        """Manda un webhook firmado y corre lo que queda para después de confirmar."""
        bandeja = bandeja or self.bandeja
        cuerpo = json.dumps({"id_evento": id_evento, "entradas": list(entradas), "estados": list(estados), **extra}).encode()
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("djangom_bandeja:webhook", args=[bandeja.clave]), cuerpo, content_type="application/json",
                headers={"X-Firma": firma if firma is not None else firmar(cuerpo)},
            )  # fmt: skip

    def conversacion(self, identidad="persona-1", bandeja=None, **campos) -> Conversacion:
        """Una conversación ya existente, sin pasar por el webhook."""
        bandeja = bandeja or self.bandeja
        fila, _ = IdentidadDeCanal.objects.get_or_create(bandeja=bandeja, id_externo=identidad)
        return Conversacion.objects.create(bandeja=bandeja, identidad=fila, **campos)
