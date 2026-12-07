"""Formateador de logging en JSON, una línea por evento, para LOG_FORMATO=json (ver ajustes.registro)."""

import json
import logging
from datetime import UTC, datetime


class FormatoJSON(logging.Formatter):
    """{"hora", "nivel", "logger", "mensaje"} y, si los hay, "excepcion" y "status_code"/"ruta" de django.request.

    La hora va en UTC con zona (ISO 8601): el log de Coolify no sabe la zona del servidor.
    """

    def format(self, record: logging.LogRecord) -> str:
        evento = {
            "hora": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "logger": record.name,
            "mensaje": record.getMessage(),
        }
        if hasattr(record, "status_code"):
            evento["status_code"] = record.status_code
        peticion = getattr(record, "request", None)
        if peticion is not None and hasattr(peticion, "path"):
            evento["ruta"] = peticion.path
        if record.exc_info:
            evento["excepcion"] = self.formatException(record.exc_info)
        return json.dumps(evento, ensure_ascii=False, default=str)
