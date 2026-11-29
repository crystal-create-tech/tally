import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone

current_request_id: ContextVar[str | None] = ContextVar("current_request_id", default=None)

BUILT_IN_RECORD_ATTRIBUTES = frozenset(
    vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None))
) | {"message", "asctime", "request_id", "color_message"}

UVICORN_LOGGER_NAMES = ("uvicorn", "uvicorn.error")

POSTGRES_DETAIL_LINE_PATTERN = re.compile(r"^(\s*DETAIL:).*$", re.MULTILINE)


class JsonFormatter(logging.Formatter):
    def formatException(self, exc_info) -> str:
        return POSTGRES_DETAIL_LINE_PATTERN.sub(r"\1 [redacted]", super().formatException(exc_info))

    def format(self, record: logging.LogRecord) -> str:
        log_entry = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        for attribute_name, attribute_value in vars(record).items():
            if attribute_name not in BUILT_IN_RECORD_ATTRIBUTES:
                log_entry[attribute_name] = attribute_value
        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_entry, default=str)


def install_request_id_record_factory() -> None:
    previous_record_factory = logging.getLogRecordFactory()
    if getattr(previous_record_factory, "adds_request_id", False):
        return

    def record_factory_with_request_id(*factory_arguments, **factory_keyword_arguments) -> logging.LogRecord:
        new_record = previous_record_factory(*factory_arguments, **factory_keyword_arguments)
        new_record.request_id = current_request_id.get()
        return new_record

    record_factory_with_request_id.adds_request_id = True
    logging.setLogRecordFactory(record_factory_with_request_id)


def configure_logging(log_level: str) -> None:
    install_request_id_record_factory()
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(JsonFormatter())
    root_logger = logging.getLogger()
    root_logger.handlers = [stdout_handler]
    root_logger.setLevel(log_level)
    for uvicorn_logger_name in UVICORN_LOGGER_NAMES:
        uvicorn_logger = logging.getLogger(uvicorn_logger_name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    uvicorn_access_logger = logging.getLogger("uvicorn.access")
    uvicorn_access_logger.handlers = []
    uvicorn_access_logger.propagate = False
