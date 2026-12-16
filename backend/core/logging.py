"""Logging shared by the reusable package and API entry points."""

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from loguru import logger as _logger
except ModuleNotFoundError:
    logging.basicConfig(level=logging.INFO)

    class _FallbackLogger:
        def __init__(self) -> None:
            self._logger = logging.getLogger("medical_graph")

        def bind(self, **_: Any) -> "_FallbackLogger":
            return self

        def info(self, message: str, *args: Any, **kwargs: Any) -> None:
            self._logger.info(message, *args, **kwargs)

        def warning(self, message: str, *args: Any, **kwargs: Any) -> None:
            self._logger.warning(message, *args, **kwargs)

        def error(self, message: str, *args: Any, **kwargs: Any) -> None:
            self._logger.error(message, *args, **kwargs)

        def debug(self, message: str, *args: Any, **kwargs: Any) -> None:
            self._logger.debug(message, *args, **kwargs)

        def exception(self, message: str, *args: Any, **kwargs: Any) -> None:
            self._logger.exception(message, *args, **kwargs)

    _logger = _FallbackLogger()


_SENSITIVE_PATTERNS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;]+"),
    re.compile(r'(?i)((?:password|password_hash|access_token|token)\s*[=:]\s*)[^\s,;}]+'),
    re.compile(r'(?i)("(?:password|password_hash|access_token|token)"\s*:\s*")[^"]*'),
)


def redact_sensitive(value: Any) -> str:
    """Remove credentials from arbitrary log values."""
    text = str(value)
    for pattern in _SENSITIVE_PATTERNS:
        text = pattern.sub(r"\1[REDACTED]", text)
    return text


class _RedactingLogger:
    def __init__(self, wrapped: Any, suppressed: bool = False) -> None:
        self._wrapped = wrapped
        self._suppressed = suppressed

    def bind(self, **kwargs: Any) -> "_RedactingLogger":
        return _RedactingLogger(
            self._wrapped.bind(**kwargs),
            suppressed=self._suppressed or bool(kwargs.get("agent_io")),
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)

    def info(self, message: Any, *args: Any, **kwargs: Any) -> None:
        if not self._suppressed:
            self._wrapped.info(redact_sensitive(message), *args, **kwargs)

    def warning(self, message: Any, *args: Any, **kwargs: Any) -> None:
        if not self._suppressed:
            self._wrapped.warning(redact_sensitive(message), *args, **kwargs)

    def error(self, message: Any, *args: Any, **kwargs: Any) -> None:
        if not self._suppressed:
            self._wrapped.error(redact_sensitive(message), *args, **kwargs)

    def debug(self, message: Any, *args: Any, **kwargs: Any) -> None:
        if not self._suppressed:
            self._wrapped.debug(redact_sensitive(message), *args, **kwargs)

    def exception(self, message: Any, *args: Any, **kwargs: Any) -> None:
        if not self._suppressed:
            self._wrapped.exception(redact_sensitive(message), *args, **kwargs)


logger = _RedactingLogger(_logger)


def _is_medical_graph_log(record: Dict[str, Any]) -> bool:
    # Agent input/output may contain full medical reports and is never persisted.
    if record["extra"].get("agent_io", False):
        return False
    record["message"] = redact_sensitive(record["message"])
    return "[MedicalGraph]" in record["message"]


def configure_logging(log_dir: Optional[Path] = None) -> None:
    """Configure application log sinks once."""
    if getattr(_logger, "_medical_graph_log_sinks_configured_v3", False):
        return
    if not hasattr(_logger, "add"):
        return

    destination = log_dir or Path.cwd() / "logs"
    destination.mkdir(parents=True, exist_ok=True)
    log_level = os.getenv("MEDICAL_GRAPH_LOG_LEVEL", "INFO")
    _logger.remove()
    _logger.add(
        sys.stderr,
        level=log_level,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level} | {message}",
        filter=_is_medical_graph_log,
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    _logger.add(
        destination / "{time:YYYYMMDD}.txt",
        level=log_level,
        format="{message}",
        filter=_is_medical_graph_log,
        rotation="00:00",
        encoding="utf-8",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    setattr(_logger, "_medical_graph_log_sinks_configured_v3", True)
    logger.info(f"[MedicalGraph][logging] logging enabled level={log_level}")
