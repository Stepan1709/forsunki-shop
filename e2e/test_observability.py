"""Метрики в Prometheus и сквозная трасса в Jaeger после настоящей покупки.

Профили monitoring и tracing запускает `make up-full`; на обычном `make up` эти тесты пропускаются с указанием причины.
"""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import SiteVisitor, reachable, wait_for

PROMETHEUS = "http://localhost:9090"
JAEGER = "http://localhost:16686"


@pytest.fixture(scope="module")
def prometheus() -> str:
    if not reachable(f"{PROMETHEUS}/-/ready"):
        pytest.skip("Prometheus не запущен (профиль monitoring)")
    return PROMETHEUS


@pytest.fixture(scope="module")
def jaeger() -> str:
    if not reachable(JAEGER):
        pytest.skip("Jaeger не запущен (профиль tracing)")
    # Интерфейс есть, а API другой (сменилась версия Jaeger): это ошибка, а не повод пропустить проверку.
    assert httpx.get(f"{JAEGER}/api/v3/services", timeout=10).status_code == 200
    return JAEGER


def test_prometheus_sees_every_service(prometheus: str) -> None:
    targets = httpx.get(f"{prometheus}/api/v1/targets", timeout=10).json()["data"]["activeTargets"]
    health = {t["labels"]["job"]: t["health"] for t in targets}
    for job in ("api", "web", "worker", "bot", "rabbitmq"):
        assert health.get(job) == "up", health


@pytest.mark.parametrize(
    "expression",
    [
        'sum(http_requests_total{job="api"}) > 0',
        'sum(http_requests_total{job="web"}) > 0',
        'max(orders_by_status{status="PAID"}) > 0',  # воркер обновляет раз в 15 секунд
        'sum(consumer_messages_total{outcome="processed"}) > 0',
        'count(rabbitmq_detailed_queue_messages_ready{queue=~".*[.]dlq"}) > 0',
    ],
)
def test_metrics_reflect_purchase(prometheus: str, buyer: SiteVisitor, expression: str) -> None:
    def query() -> list[dict[str, Any]]:
        response = httpx.get(f"{prometheus}/api/v1/query", params={"query": expression}, timeout=10)
        result: list[dict[str, Any]] = response.json()["data"]["result"]
        return result

    wait_for(f"метрика {expression}", query)


def test_one_trace_covers_the_whole_purchase(jaeger: str, buyer: SiteVisitor) -> None:
    operations = wait_for(
        "трасса «POST /checkout» через все сервисы", lambda: checkout_trace(jaeger)
    )
    assert operations >= {
        "POST /orders",
        "publish order.created",
        "consume payments.order_created",
        "deliver webhook",
        "POST /payments/webhook",
        "consume notifications.order_paid",
    }


def checkout_trace(jaeger: str) -> set[str]:
    """Операции трассы, прошедшей через сайт, api, воркер и провайдера; пусто, если её ещё нет."""
    now = datetime.now(UTC)
    params = {
        "query.service_name": "web",
        "query.operation_name": "POST /checkout",
        "query.start_time_min": (now - timedelta(minutes=15)).isoformat(),
        "query.start_time_max": (now + timedelta(minutes=1)).isoformat(),
        "query.search_depth": "10",
    }
    response = httpx.get(f"{jaeger}/api/v3/traces", params=params, timeout=10)
    if response.status_code == 404:  # трасс пока нет
        return set()
    services: dict[str, set[str]] = defaultdict(set)
    spans: dict[str, set[str]] = defaultdict(set)
    for resource in response.raise_for_status().json()["result"]["resourceSpans"]:
        attributes = {
            a["key"]: a["value"].get("stringValue") for a in resource["resource"]["attributes"]
        }
        for scope in resource["scopeSpans"]:
            for span in scope["spans"]:
                services[span["traceId"]].add(attributes["service.name"])
                spans[span["traceId"]].add(span["name"])
    for trace_id, names in services.items():
        if names >= {"web", "api", "worker", "payment_stub"}:
            return spans[trace_id]
    return set()
