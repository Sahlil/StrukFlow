"""Shared utility helpers: environment loading, MIME lookup, and retry backoff."""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")

EXT_TO_MIME: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(EXT_TO_MIME.keys())


def load_project_env() -> None:
    """Load environment variables from .env if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(override=False)


def get_mime_type(file_path: str | Path) -> str:
    """Return the MIME type for a supported receipt file extension.

    Raises:
        ValueError: If the file extension is not supported.
    """
    ext = Path(file_path).suffix.lower()
    mime = EXT_TO_MIME.get(ext)
    if not mime:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(
            f"Format file '{ext or '<tanpa ekstensi>'}' tidak didukung. "
            f"Format yang didukung: {supported}"
        )
    return mime


def is_supported_receipt_file(file_path: str | Path) -> bool:
    """Check whether a path has a supported receipt extension."""
    return Path(file_path).suffix.lower() in SUPPORTED_EXTENSIONS


def retry_with_backoff(
    func: Callable[[], T],
    *,
    max_retries: int = 3,
    initial_delay: float = 1.0,
    backoff_factor: float = 2.0,
    max_delay: float = 30.0,
    retryable_check: Callable[[Exception], bool] | None = None,
    logger: logging.Logger | None = None,
    operation_name: str = "operation",
) -> T:
    """Execute ``func`` with exponential backoff on transient failures.

    Args:
        func: Zero-argument callable to execute.
        max_retries: Maximum number of retry attempts after the initial call.
        initial_delay: Initial wait duration in seconds before the first retry.
        backoff_factor: Multiplier applied to delay on each consecutive retry.
        max_delay: Upper bound for wait duration in seconds.
        retryable_check: Optional predicate returning True if an exception should be retried.
        logger: Optional logger for warning messages.
        operation_name: Descriptive label used in warning logs.

    Returns:
        The return value of ``func``.
    """
    attempt = 0
    delay = max(0.0, initial_delay)

    while True:
        try:
            return func()
        except Exception as exc:
            should_retry = (
                retryable_check(exc)
                if retryable_check is not None
                else isinstance(exc, (ConnectionError, TimeoutError))
            )
            if not should_retry or attempt >= max_retries:
                raise

            attempt += 1
            jitter = random.uniform(0.0, 0.25 * delay) if delay > 0 else 0.0
            sleep_for = min(delay + jitter, max_delay)
            if logger is not None:
                logger.warning(
                    "%s gagal (percobaan %d/%d): %s. Mencoba lagi dalam %.2f detik...",
                    operation_name,
                    attempt,
                    max_retries,
                    exc,
                    sleep_for,
                )
            if sleep_for > 0:
                time.sleep(sleep_for)
            delay = min(delay * backoff_factor, max_delay)
