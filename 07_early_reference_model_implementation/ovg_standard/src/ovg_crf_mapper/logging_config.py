from __future__ import annotations

import logging
import sys
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
DATE_FORMAT = "%H:%M:%S"

_QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "openai",
    "sentence_transformers",
    "transformers",
    "torch",
    "huggingface_hub",
)


def configure_logging(
    level: str = "INFO",
    *,
    log_file: Path | None = None,
) -> None:
    """Configure application logging to stderr and an optional file."""
    numeric = getattr(logging, level.upper(), logging.INFO)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(
        level=numeric,
        format=LOG_FORMAT,
        datefmt=DATE_FORMAT,
        handlers=handlers,
        force=True,
    )

    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def attach_run_log_file(log_file: Path) -> logging.Handler:
    """Append a run-scoped log file without replacing existing handlers."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
    logging.getLogger().addHandler(handler)
    return handler


def field_label(field) -> str:
    """Short human-readable field identifier for log lines."""
    label = (field.label or "").replace("\n", " ").strip()
    if len(label) > 60:
        label = label[:57] + "..."
    return f"{field.form}/{field.variable}" + (f' "{label}"' if label else "")
