import logging

import httpx
import pytest


def test_idempotent_operation_retries_transport_error_then_succeeds():
    from app.http_retry import RetryPolicy, execute_with_retry

    attempts = 0

    def operation():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("timed out")
        return "ok"

    result = execute_with_retry(
        operation,
        policy=RetryPolicy(max_attempts=2, idempotent=True),
        service="test",
        operation_name="read",
        sleep=lambda _seconds: None,
    )

    assert result == "ok"
    assert attempts == 2


def test_retryable_http_status_is_retried():
    from app.http_retry import RetryPolicy, execute_with_retry

    attempts = 0
    request = httpx.Request("GET", "https://example.test")

    def operation():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            response = httpx.Response(503, request=request)
            raise httpx.HTTPStatusError(
                "unavailable", request=request, response=response
            )
        return "ok"

    assert execute_with_retry(
        operation,
        policy=RetryPolicy(max_attempts=2, idempotent=True),
        service="test",
        operation_name="read",
        sleep=lambda _seconds: None,
    ) == "ok"
    assert attempts == 2


def test_idempotent_operation_retries_matching_result_then_succeeds():
    from app.http_retry import RetryPolicy, execute_with_retry

    results = ["busy", "ok"]
    waits = []

    result = execute_with_retry(
        lambda: results.pop(0),
        policy=RetryPolicy(max_attempts=2, idempotent=True),
        service="test",
        operation_name="read",
        retry_if_result=lambda value: value == "busy",
        sleep=waits.append,
    )

    assert result == "ok"
    assert results == []
    assert waits == [1.0]


def test_non_idempotent_operation_does_not_retry_ambiguous_timeout():
    from app.http_retry import RetryPolicy, execute_with_retry

    attempts = 0

    def operation():
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("ambiguous")

    with pytest.raises(httpx.ReadTimeout):
        execute_with_retry(
            operation,
            policy=RetryPolicy(max_attempts=2, idempotent=False),
            service="test",
            operation_name="create",
            sleep=lambda _seconds: None,
        )

    assert attempts == 1


def test_non_retryable_http_status_is_not_retried():
    from app.http_retry import RetryPolicy, execute_with_retry

    attempts = 0
    request = httpx.Request("GET", "https://example.test")

    def operation():
        nonlocal attempts
        attempts += 1
        response = httpx.Response(400, request=request)
        raise httpx.HTTPStatusError(
            "bad request", request=request, response=response
        )

    with pytest.raises(httpx.HTTPStatusError):
        execute_with_retry(
            operation,
            policy=RetryPolicy(max_attempts=2, idempotent=True),
            service="test",
            operation_name="read",
            sleep=lambda _seconds: None,
        )

    assert attempts == 1


def test_retry_exhaustion_keeps_safe_metadata_and_cause():
    from app.http_retry import (
        RetryExhausted,
        RetryPolicy,
        execute_with_retry,
    )

    waits = []

    with pytest.raises(RetryExhausted) as error:
        execute_with_retry(
            lambda: (_ for _ in ()).throw(httpx.ConnectError("down")),
            policy=RetryPolicy(max_attempts=2, idempotent=True),
            service="saihe",
            operation_name="inventory",
            safe_context={"batch_size": 200, "page": 3},
            sleep=waits.append,
        )

    assert error.value.attempts == 2
    assert error.value.status_code is None
    assert isinstance(error.value.__cause__, httpx.ConnectError)
    assert "batch_size=200" in str(error.value)
    assert "page=3" in str(error.value)
    assert waits == [1.0]


def test_retry_logs_drop_unapproved_context_keys(caplog):
    from app.http_retry import RetryPolicy, execute_with_retry

    attempts = 0

    def operation():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("secret-in-upstream-message")
        return "ok"

    with caplog.at_level(logging.WARNING, logger="inventory_alert.http_retry"):
        execute_with_retry(
            operation,
            policy=RetryPolicy(max_attempts=2, idempotent=True),
            service="saihe",
            operation_name="listing",
            safe_context={
                "page": 1,
                "token": "must-not-leak",
                "open_id": "must-not-leak-either",
            },
            sleep=lambda _seconds: None,
        )

    log_text = caplog.text
    assert "service=saihe" in log_text
    assert "operation=listing" in log_text
    assert "page=1" in log_text
    assert "must-not-leak" not in log_text
    assert "secret-in-upstream-message" not in log_text


def test_safe_http_error_context_keeps_diagnostics_and_redacts_identifiers():
    from app.http_retry import safe_http_error_context

    request = httpx.Request("POST", "https://example.test")
    response = httpx.Response(
        400,
        headers={"x-tt-logid": "trace_ABC-123"},
        json={
            "code": 40017,
            "message": "参数错误 ASIN=B001 token=top-secret",
        },
        request=request,
    )
    error = httpx.HTTPStatusError(
        "private-upstream-text",
        request=request,
        response=response,
    )

    context = safe_http_error_context(error)

    assert "HTTP 400" in context
    assert "code=40017" in context
    assert "log_id=trace_ABC-123" in context
    assert "参数错误" in context
    assert "B001" not in context
    assert "top-secret" not in context
    assert "token" not in context
    assert "private-upstream-text" not in context


def test_safe_http_error_context_rejects_unsafe_code_trace_and_malformed_json():
    from app.http_retry import safe_http_error_context

    request = httpx.Request("GET", "https://example.test")
    response = httpx.Response(
        503,
        headers={"x-tt-logid": "unsafe trace/value"},
        content=b"not-json secret-value",
        request=request,
    )
    error = httpx.HTTPStatusError(
        "secret-value", request=request, response=response
    )

    context = safe_http_error_context(error)

    assert context == "HTTP 503"
    assert "secret-value" not in context
