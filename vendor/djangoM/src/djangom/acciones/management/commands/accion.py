"""CLI de acciones, con salida corta pensada para agentes:

    python manage.py accion catalogo [--usuario ana] [--json]
    python manage.py accion esquema ventas.enviar
    python manage.py accion ejecutar ventas.enviar --usuario ana --datos '{"id": 7}' [--simular] [--clave K] [--json]
    python manage.py accion ejecutar ventas.enviar --token dm_… --datos '{"id": 7}' [--confirmacion 12]

Con --token (de vía "cli") actúa como el usuario del token y además pasa por el alcance propio del token. Si la acción
pide confirmación, termina con «confirmacion: …» y el id que una persona aprueba en el CRM; se repite con
--confirmacion <id>. Ojo: un token en la línea de comandos queda en el historial del shell.

Corre con vía "cli": pasa por el permiso del usuario y por el alcance de agentes, igual que MCP. Termina con código 1 y
el motivo si la acción no se ejecuta.
"""

import json

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from djangom import contexto
from djangom.acciones import ErrorDeAccion, RequiereConfirmacion, catalogo, ejecutar
from djangom.acciones.registro import obtener
from djangom.acciones.tokens import autenticar, usar_token


class Command(BaseCommand):
    help = "Lista, describe o ejecuta acciones del catálogo como un usuario, por la vía 'cli'."

    def add_arguments(self, parser):
        parser.add_argument("orden", choices=["catalogo", "esquema", "ejecutar"])
        parser.add_argument("nombre", nargs="?", help="Nombre de la acción (esquema, ejecutar).")
        parser.add_argument("--usuario", help="Usuario que ejecuta (obligatorio para ejecutar).")
        parser.add_argument("--datos", default="{}", help="Entrada en JSON.")
        parser.add_argument("--simular", action="store_true", help="Revierte todo y muestra lo que pasaría.")
        parser.add_argument("--clave", default="", help="Clave de idempotencia: repetirla no repite la operación.")
        parser.add_argument("--json", action="store_true", help="Salida en JSON.")
        parser.add_argument(
            "--token", help="Token de agente de vía 'cli' (en vez de --usuario): actúa como su usuario."
        )
        parser.add_argument("--confirmacion", type=int, help="Id de una confirmación ya aprobada por una persona.")

    def handle(self, *args, **opciones):
        orden = opciones["orden"]
        if orden == "catalogo":
            return self._catalogo(opciones)
        if not opciones["nombre"]:
            raise CommandError(f"`accion {orden}` necesita el nombre de la acción.")
        if orden == "esquema":
            return self._esquema(opciones["nombre"])
        return self._ejecutar(opciones)

    def _usuario(self, nombre: str | None):
        if not nombre:
            return None
        try:
            return get_user_model().objects.get_by_natural_key(nombre)
        except get_user_model().DoesNotExist:
            raise CommandError(f"No existe el usuario {nombre!r}.") from None

    def _quien(self, opciones):
        """(usuario, contexto): el del token si llega --token; si no, el de --usuario por la vía "cli"."""
        if opciones.get("token"):
            if opciones.get("usuario"):
                raise CommandError("Usa --token o --usuario, no los dos.")
            try:
                token = autenticar(opciones["token"], via="cli")
            except ErrorDeAccion as error:
                raise CommandError(error.mensaje) from None
            return token.usuario, usar_token(token)
        return self._usuario(opciones.get("usuario")), contexto.usar(via="cli")

    def _catalogo(self, opciones) -> None:
        usuario, ctx = self._quien(opciones)
        with ctx:
            lista = catalogo(usuario)
        if opciones["json"]:
            filas = [
                {"nombre": a.nombre, "efecto": a.efecto.value, "permiso": a.permiso_base, "version": a.version,
                 "solo_personas": bool(a.solo_personas), "descripcion": a.descripcion}
                for a in lista
            ]  # fmt: skip
            self.stdout.write(json.dumps(filas, ensure_ascii=False))
            return
        for a in lista:
            resumen = a.descripcion.splitlines()[0] if a.descripcion else ""
            marca = "  solo-personas" if a.solo_personas else ""
            self.stdout.write(
                f"{a.nombre}  {a.efecto.value}  {a.permiso_base}  v{a.version}{marca}  {resumen}".rstrip()
            )
        self.stdout.write(f"{len(lista)} acciones.")

    def _esquema(self, nombre: str) -> None:
        try:
            definicion = obtener(nombre)
        except ErrorDeAccion as error:
            raise CommandError(error.mensaje) from None
        self.stdout.write(json.dumps(definicion.esquema(), ensure_ascii=False))

    def _ejecutar(self, opciones) -> None:
        usuario, ctx = self._quien(opciones)
        if usuario is None:
            raise CommandError("`accion ejecutar` necesita --usuario o --token.")
        try:
            datos = json.loads(opciones["datos"])
        except json.JSONDecodeError as error:
            raise CommandError(f"--datos no es JSON válido: {error}.") from None
        try:
            with ctx:
                hecho = ejecutar(
                    opciones["nombre"], usuario, datos, simular=opciones["simular"],
                    clave_idempotencia=opciones["clave"], confirmacion=opciones.get("confirmacion"),
                )  # fmt: skip
        except ErrorDeAccion as error:
            detalle = "".join(f"\n  {e['campo'] or '-'}: {e['mensaje']}" for e in error.errores)
            if isinstance(error, RequiereConfirmacion) and error.confirmacion is not None:
                detalle += f"\n  confirmacion={error.confirmacion}"
            raise CommandError(f"{error.resultado}: {error.mensaje}{detalle}") from None
        estado = "simulada" if hecho.simulada else ("repetida" if hecho.repetida else "ok")
        if opciones["json"]:
            self.stdout.write(json.dumps({"resultado": estado, "ejecucion": hecho.ejecucion, "salida": hecho.salida},
                                         ensure_ascii=False))  # fmt: skip
            return
        self.stdout.write(f"{estado} {hecho.accion} ejecucion={hecho.ejecucion}")
        self.stdout.write(json.dumps(hecho.salida, ensure_ascii=False))
