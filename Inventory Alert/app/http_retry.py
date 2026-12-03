from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TypeVar

import httpx


LOGGER = logging.getLogger("inventory_alert.http_retry")
T = TypeVar("T")

_DEFAULT_RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_SAFE_CONTEXT_KEYS = frozenset({
    "attempt_group",
    "batch_size",
    "country",
    "dataset",
    "page",
    "page_size",
})
_SAFE_CODE = re.compile(r"(?:-?\d{1,18}|[A-Z][A-Z0-9_]{0,31})")
_SAFE_TRACE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_ASCII_SENSITIVE_FRAGMENT = re.compile(r"[A-Za-z0-9_./:=@-]+")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 2
    idempotent: bool = False
    retry_statuses: frozenset[int] = field(
        default_factory=lambda: _DEFAULT_RETRY_STATUSES
    )
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 8.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if self.base_delay_seconds < 0 or self.max_delay_seconds < 0:
            raise ValueError("retry delays must not be negative")


class RetryExhausted(RuntimeError):
    def __init__(
        self,
        *,
        service: str,
        operation_name: str,
        attempts: int,
        status_code: int | None,
        safe_context: Mapping[str, object],
    ) -> None:
        self.service = service
        self.operation_name = operation_name
        self.attempts = attempts
        self.status_code = status_code
        self.safe_context = dict(safe_context)
        details = _format_context(self.safe_context)
        status = (
            f", status={status_code}"
            if status_code is not None
            else ""
        )
        context = f", {details}" if details else ""
        super().__init__(
            f"{service} {operation_name} request failed after "
            f"{attempts} attempts{status}{context}"
        )


def execute_with_retry(
    operation: Callable[[], T],
    *,
    policy: RetryPolicy,
    service: str,
    operation_name: str,
    safe_context: Mapping[str, object] | None = None,
    retry_if_result: Callable[[T], bool] | None = None,
    logger: logging.Logger = LOGGER,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    context = _safe_context(safe_context or {})
    attempts_allowed = policy.max_attempts if policy.idempotent else 1
    for attempt in range(1, attempts_allowed + 1):
        try:
            result = operation()
        except httpx.HTTPError as exc:
            status_code = _status_code(exc)
            retryable = _is_retryable(exc, policy)
            if not retryable or attempt >= attempts_allowed:
                if retryable and attempts_allowed > 1:
                    logger.error(
                        "HTTP retry exhausted service=%s operation=%s "
                        "attempt=%d max_attempts=%d exception=%s "
                        "status=%s%s",
                        service,
                        operation_name,
                        attempt,
                        attempts_allowed,
                        type(exc).__name__,
                        status_code,
                        _context_suffix(context),
                    )
                    raise RetryExhausted(
                        service=service,
                        operation_name=operation_name,
                        attempts=attempt,
                        status_code=status_code,
                        safe_context=context,
                    ) from exc
                raise
            delay = min(
                policy.base_delay_seconds * (2 ** (attempt - 1)),
                policy.max_delay_seconds,
            )
            logger.warning(
                "HTTP retry scheduled service=%s operation=%s "
                "attempt=%d max_attempts=%d exception=%s status=%s "
                "delay_seconds=%s%s",
                service,
                operation_name,
                attempt,
                attempts_allowed,
                type(exc).__name__,
                status_code,
                delay,
                _context_suffix(context),
            )
            sleep(delay)
            continue
        if retry_if_result is None or not retry_if_result(result):
            return result
        if attempt >= attempts_allowed:
            return result
        delay = min(
            policy.base_delay_seconds * (2 ** (attempt - 1)),
            policy.max_delay_seconds,
        )
        logger.warning(
            "Result retry scheduled service=%s operation=%s "
            "attempt=%d max_attempts=%d delay_seconds=%s%s",
            service,
            operation_name,
            attempt,
            attempts_allowed,
            delay,
            _context_suffix(context),
        )
        sleep(delay)
    raise AssertionError("retry loop did not return or raise")


def root_http_error(exc: BaseException) -> BaseException:
    if isinstance(exc, RetryExhausted) and exc.__cause__ is not None:
        return exc.__cause__
    return exc


def safe_http_error_context(
    exc: BaseException,
    *,
    code_fields: tuple[str, ...] = ("code",),
    message_fields: tuple[str, ...] = ("message", "msg"),
    trace_fields: tuple[str, ...] = ("log_id", "request_id"),
    trace_headers: tuple[str, ...] = ("x-tt-logid", "x-request-id"),
) -> str:
    cause = root_http_error(exc)
    if not isinstance(cause, httpx.HTTPStatusError):
        return ""
    return safe_http_response_context(
        cause.response,
        code_fields=code_fields,
        message_fields=message_fields,
        trace_fields=trace_fields,
        trace_headers=trace_headers,
    )


def safe_http_response_context(
    response: httpx.Response,
    *,
    code_fields: tuple[str, ...] = ("code",),
    message_fields: tuple[str, ...] = ("message", "msg"),
    trace_fields: tuple[str, ...] = ("log_id", "request_id"),
    trace_headers: tuple[str, ...] = ("x-tt-logid", "x-request-id"),
) -> str:
    payload: dict = {}
    try:
        decoded = response.json()
        if isinstance(decoded, dict):
            payload = decoded
    except (ValueError, TypeError):
        pass

    parts = [f"HTTP {response.status_code}"]
    code = _first_safe_value(payload, code_fields, _SAFE_CODE)
    if code:
        parts.append(f"code={code}")
    trace_id = _first_safe_value(payload, trace_fields, _SAFE_TRACE_ID)
    if not trace_id:
        trace_id = _first_safe_header(
            response, trace_headers, _SAFE_TRACE_ID
        )
    if trace_id:
        parts.append(f"log_id={trace_id}")
    message = _first_string(payload, message_fields)
    if message:
        safe_message = _sanitize_message(message)
        if safe_message:
            parts.append(f"message={safe_message}")
    return ", ".join(parts)


def _first_safe_value(
    payload: Mapping[str, object],
    fields: tuple[str, ...],
    pattern: re.Pattern[str],
) -> str:
    for field_name in fields:
        value = payload.get(field_name)
        text = str(value) if isinstance(value, (str, int)) else ""
        if pattern.fullmatch(text):
            return text
    return ""


def _first_safe_header(
    response: httpx.Response,
    fields: tuple[str, ...],
    pattern: re.Pattern[str],
) -> str:
    for field_name in fields:
        value = response.headers.get(field_name, "")
        if pattern.fullmatch(value):
            return value
    return ""


def _first_string(
    payload: Mapping[str, object], fields: tuple[str, ...]
) -> str:
    for field_name in fields:
        value = payload.get(field_name)
        if isinstance(value, str):
            return value
    return ""


def _sanitize_message(value: str) -> str:
    redacted = _ASCII_SENSITIVE_FRAGMENT.sub("[REDACTED]", value)
    redacted = re.sub(
        r"(?:\[REDACTED\]\s*)+", "[REDACTED] ", redacted
    )
    return redacted.strip()[:200]


def _is_retryable(exc: httpx.HTTPError, policy: RetryPolicy) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in policy.retry_statuses
    return isinstance(exc, httpx.TransportError)


def _status_code(exc: httpx.HTTPError) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return None


def _safe_context(values: Mapping[str, object]) -> dict[str, object]:
    return {
        key: value
        for key, value in values.items()
        if key in _SAFE_CONTEXT_KEYS
        and isinstance(value, (str, int, float, bool, type(None)))
    }


def _format_context(values: Mapping[str, object]) -> str:
    return ", ".join(
        f"{key}={values[key]}" for key in sorted(values)
    )


def _context_suffix(values: Mapping[str, object]) -> str:
    formatted = _format_context(values)
    return f" {formatted}" if formatted else ""
