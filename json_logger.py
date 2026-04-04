"""
Structured JSON logging for the Grafana / Loki pipeline.

Architecture: Service (stdout JSON) → Alloy → Loki → Grafana

Call ``setup_logging()`` once at process startup, before any other code runs.
"""

import json
import logging
import os
import sys
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    """Converts Python log records into single-line JSON on stdout."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "service": os.getenv("SERVICE_NAME", "ocr-service"),
            "message": record.getMessage(),
        }

        # Merge extra fields supplied via  extra={"fields": {...}}
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for k, v in fields.items():
                if k not in payload:
                    payload[k] = v

        # Include traceback when logger.exception() or exc_info=True is used
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(
            {k: v for k, v in payload.items() if v is not None},
            ensure_ascii=True,
        )


def setup_logging() -> None:
    """Replace root logger handlers with a single JSON stdout handler."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = [handler]
