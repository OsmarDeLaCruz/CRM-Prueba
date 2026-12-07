"""Lo que comparten las siembras: usuarios con sesión abierta, datos al azar reproducibles y la bitácora en lote.

Cada módulo vive en `carga/siembra/<modulo>.py` con:

    DEPENDE = ("contactos",)          # módulos que se siembran antes
    def sembrar(ctx: Contexto) -> dict  # devuelve las muestras que lee su escenario de k6 (pks, palabras…)

La siembra va con bulk_create, no con los servicios: el volumen de 3 años tardaría horas fila por fila.
Lo que los servicios dejarían de paso (bitácora, existencias, folios) lo crea cada siembra a mano, para que la base
quede como la dejaría el uso real.
"""

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone

from djangom import permisos
from djangom.auditoria.models import Registro

NOMBRES = (
    "José María Ana Luis Carmen Jorge Lucía Miguel Sofía Andrés Valeria Ramón Paula Héctor Mónica Raúl Elena Iván "
    "Gabriela Óscar Teresa Julián Renata Ángel Fernanda Ignacio Daniela Rubén Ximena Tomás"
).split()
APELLIDOS = (
    "Pérez Gómez Hernández López Martínez González Rodríguez Sánchez Ramírez Cruz Flores Morales Jiménez Núñez "
    "Ortiz Vázquez Castillo Ruiz Mendoza Aguilar Muñoz Ibáñez Domínguez Treviño Salazar Peña Ríos Zúñiga Báez"
).split()
GIROS = (
    "Industrial Comercial Logística Alimentos Construcciones Servicios Distribuidora Agrícola Textil Química "
    "Metalúrgica Farmacéutica Automotriz Papelera Eléctrica Hidráulica Médica Educativa Turística Minera"
).split()
SOCIEDADES = ("S.A. de C.V.", "S. de R.L. de C.V.", "S.A.P.I. de C.V.", "S.C.")


@dataclass
class Contexto:
    escala: float
    azar: random.Random
    jefes: list
    vendedores: list
    hoy: datetime = field(default_factory=timezone.now)

    @property
    def usuarios(self):
        return self.jefes + self.vendedores

    def n(self, base: int) -> int:
        """`base` filas a escala 1 (una empresa mediana tras unos 3 años de uso)."""
        return max(1, int(base * self.escala))

    def fecha(self, dias_atras: int = 3 * 365):
        return self.hoy - timedelta(days=self.azar.randint(0, dias_atras), minutes=self.azar.randint(0, 1440))

    def persona(self) -> str:
        a = self.azar
        return f"{a.choice(NOMBRES)} {a.choice(APELLIDOS)} {a.choice(APELLIDOS)}"

    def empresa(self) -> str:
        a = self.azar
        return f"{a.choice(APELLIDOS)} {a.choice(GIROS)} {a.choice(SOCIEDADES)}"


def usuarios(total: int, jefes: int) -> tuple[list, list]:
    """`total` cuentas (u0…), las primeras `jefes` con rol jefe y el resto vendedor; una sola contraseña «carga»."""
    User = get_user_model()
    permisos.sincronizar()
    clave = make_password("carga")
    existentes = set(User.objects.filter(username__startswith="u").values_list("username", flat=True))
    nuevos = [
        User(username=f"u{i}", password=clave, first_name=random.choice(NOMBRES), last_name=random.choice(APELLIDOS))
        for i in range(total)
        if f"u{i}" not in existentes
    ]
    User.objects.bulk_create(nuevos)
    todos = list(User.objects.filter(username__in=[f"u{i}" for i in range(total)]).order_by("id"))
    for i, u in enumerate(todos):
        permisos.asignar_rol(u, "jefe" if i < jefes else "vendedor")
    return todos[:jefes], todos[jefes:]


def sesiones(cuentas) -> list[dict]:
    """Una sesión abierta por cuenta, como la deja el login: k6 la manda en la cookie y no paga el hash por petición."""
    salida = []
    for u in cuentas:
        s = SessionStore()
        s[SESSION_KEY] = str(u.pk)
        s[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
        s[HASH_SESSION_KEY] = u.get_session_auth_hash()
        s.set_expiry(14 * 24 * 3600)
        s.save()
        salida.append({"usuario": u.username, "sesion": s.session_key})
    return salida


def bitacora(ctx: Contexto, objetos, por_objeto: int, campo_estado: str = "", valores=()) -> int:
    """Historia de `objetos` en la bitácora: un alta y `por_objeto` cambios, con estado si se da `campo_estado`."""
    if not objetos:
        return 0
    tipo = ContentType.objects.get_for_model(type(objetos[0]))
    filas = []
    for o in objetos:
        fecha = ctx.fecha()
        filas.append(Registro(content_type=tipo, object_id=str(o.pk), objeto_texto=str(o)[:200], evento="creado",
                              fecha=fecha, usuario=ctx.azar.choice(ctx.usuarios)))  # fmt: skip
        for _ in range(por_objeto):
            fecha += timedelta(days=ctx.azar.randint(1, 30))
            extra = {}
            if campo_estado and valores:
                extra = {"estado_campo": campo_estado, "estado_valor": str(ctx.azar.choice(valores))}
            filas.append(Registro(content_type=tipo, object_id=str(o.pk), objeto_texto=str(o)[:200],
                                  evento="estado" if extra else "campo", fecha=fecha,
                                  usuario=ctx.azar.choice(ctx.usuarios), cambios={"notas": ["", "seguimiento"]},
                                  **extra))  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)
    return len(filas)
