"""Prometheus /metrics endpoint renders aioprometheus registry output."""

import asyncio
from types import SimpleNamespace

from aios import metrics as metrics_module


def test_metrics_endpoint_renders_prometheus_text():
    metrics_module._registry = None
    try:
        response = asyncio.run(
            metrics_module.get_metrics(user=SimpleNamespace(role="superadmin"))
        )
    finally:
        metrics_module._registry = None

    assert response.status_code == 200
    assert response.media_type == "text/plain; version=0.0.4"
    body = response.body.decode()
    assert "aios_http_requests_total" in body
    assert "aios_http_request_duration_seconds" in body
    assert "aios_tokens_input_total" in body
    assert "aios_tokens_output_total" in body
