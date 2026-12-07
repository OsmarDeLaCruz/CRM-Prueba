"""Textos para las pantallas (fase E): una regla, su disparador, sus pasos y un cron dichos en español.

Solo describen: nada aquí valida ni decide. Lo que no saben decir lo devuelven tal cual, para no inventar.
"""

from datetime import datetime

from croniter import croniter
from django.utils import timezone

from .models import TipoDisparador

DIAS_SEMANA = ("domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre")  # fmt: skip
TIPOS_PASO = {
    "accion": "Acción",
    "condicion": "Condición",
    "esperar": "Esperar",
    "aprobacion": "Aprobación",
    "notificar": "Notificar",
    "webhook": "Webhook saliente",
    "ia": "IA",
}
TAREAS_IA = {"clasificar": "Clasificar", "redactar": "Redactar", "extraer": "Extraer"}


def _y(partes: list[str]) -> str:
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]


def _numeros(campo: str, minimo: int, maximo: int) -> list[int] | None:
    """Los valores de un campo de cron hecho de números, comas y rangos simples; None si lleva pasos o comodines."""
    valores: list[int] = []
    for parte in campo.split(","):
        inicio, _, fin = parte.partition("-")
        if not inicio.isdigit() or (fin and not fin.isdigit()):
            return None
        a, b = int(inicio), int(fin or inicio)
        if not (minimo <= a <= b <= maximo):
            return None
        valores.extend(range(a, b + 1))
    return valores


def cron(expresion: str) -> str:
    """«Los lunes a las 08:00», «Cada 15 minutos»; si la forma no es de las comunes, cadena vacía."""
    partes = (expresion or "").split()
    if len(partes) != 5:
        return ""
    minuto, hora, dia, mes, semana = partes
    if [hora, dia, mes, semana] == ["*"] * 4:
        if minuto == "*":
            return "Cada minuto"
        if minuto.startswith("*/") and minuto[2:].isdigit():
            return f"Cada {int(minuto[2:])} minutos"
        if minuto.isdigit():
            return "Cada hora en punto" if int(minuto) == 0 else f"Cada hora, al minuto {int(minuto)}"
        return ""
    minutos, horas = _numeros(minuto, 0, 59), _numeros(hora, 0, 23)
    if not minutos or not horas or len(minutos) * len(horas) > 4:
        return ""
    horario = _y([f"{h:02d}:{m:02d}" for h in horas for m in minutos])
    a_las = f"a las {horario}"
    if dia == "*" and semana == "*":
        cuando = "Todos los días"
    elif dia == "*":
        dias = _numeros(semana, 0, 7)
        if not dias:
            return ""
        nombres = []
        for d in dias:
            nombre = DIAS_SEMANA[d % 7]
            if nombre not in nombres:
                nombres.append(nombre)
        cuando = (
            "De lunes a viernes"
            if nombres == list(DIAS_SEMANA[1:6])
            else "Los " + _y([n if n.endswith("s") else n + "s" for n in nombres])
        )
    elif semana == "*":
        dias = _numeros(dia, 1, 31)
        if not dias:
            return ""
        cuando = f"El día {_y([str(d) for d in dias])}"
        if mes == "*":
            cuando += " de cada mes"
    else:
        return ""
    if mes != "*":
        meses = _numeros(mes, 1, 12)
        if not meses:
            return ""
        cuando += " de " + _y([MESES[m - 1] for m in meses])
    return f"{cuando} {a_las}"


def proximas(expresion: str, cuantas: int = 3) -> list[datetime]:
    """Las siguientes fechas del cron en la zona del proyecto; vacío si no es válido."""
    try:
        if not croniter.is_valid(expresion):
            return []
        iterador = croniter(expresion, timezone.localtime())
        return [iterador.get_next(datetime) for _ in range(cuantas)]
    except (ValueError, KeyError):
        return []


def disparador(tipo: str, config: dict) -> str:
    config = config or {}
    if tipo == TipoDisparador.EVENTO:
        texto = f"Evento «{config.get('evento', '')}»"
        return texto + (" con filtro" if config.get("filtro") else "")
    if tipo == TipoDisparador.PROGRAMADO:
        expresion = config.get("cron", "")
        return cron(expresion) or f"Programado «{expresion}»"
    if tipo == TipoDisparador.FECHA:
        dias = int(config.get("dias") or 0)
        campo, modelo = config.get("campo", ""), config.get("modelo", "")
        if dias == 0:
            return f"El día de {campo} ({modelo})"
        cuantos = f"{abs(dias)} día{'s' if abs(dias) != 1 else ''}"
        return f"{cuantos} {'antes' if dias < 0 else 'después'} de {campo} ({modelo})"
    if tipo == TipoDisparador.MENSAJE:
        texto = f"Mensaje al bot {config['bot']}" if config.get("bot") is not None else "Mensaje a cualquier bot"
        if config.get("bandeja") is not None:
            texto += f" en la bandeja {config['bandeja']}"
        if config.get("canal"):
            texto += f" por {config['canal']}"
        return texto + (" con filtro" if config.get("filtro") else "")
    return TipoDisparador(tipo).label if tipo in TipoDisparador.values else tipo


def paso(datos: dict) -> str:
    tipo = datos.get("tipo", "")
    if tipo == "accion":
        return datos.get("accion", "")
    if tipo == "condicion":
        cuantas = len(datos.get("todas") or datos.get("alguna") or [])
        modo = "todas" if datos.get("todas") is not None else "alguna"
        return f"{cuantas} condición{'es' if cuantas != 1 else ''} ({modo})"
    if tipo == "esperar":
        if datos.get("hasta"):
            return f"Hasta {datos['hasta']}"
        d = datos.get("duracion") or {}
        partes = [f"{d[k]} {k}" for k in ("dias", "horas", "minutos") if d.get(k)]
        return " ".join(partes).replace("dias", "días")
    if tipo in ("aprobacion", "notificar"):
        return datos.get("titulo", "")
    if tipo == "webhook":
        return datos.get("url", "")
    if tipo == "ia":
        return f"{TAREAS_IA.get(datos.get('tarea'), '')} en {{{{ia.{datos.get('variable', '')}}}}}"
    return ""
