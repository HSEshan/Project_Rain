from shutil import _ntuple_diskusage as Disk

import pytest
from fastapi import Response, status
from fastapi.testclient import TestClient
from src.realtime.publisher import realtime_publisher


@pytest.fixture()
def redis_up(monkeypatch):
    # Anything non-None: /health only asks whether a publisher exists
    monkeypatch.setattr(realtime_publisher, "publisher", object())


def test_root(test_client: TestClient, redis_up) -> None:

    response: Response = test_client.get("/health")
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"status": "OK"}


def test_health_reports_redis_missing_as_degraded(test_client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(realtime_publisher, "publisher", None)

    response: Response = test_client.get("/health")
    # 200 on purpose: the compose healthchecks read only the status code, and
    # the API does serve without Redis
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"status": "degraded", "redis": "unavailable"}


@pytest.mark.parametrize("used, answer", [(84, 200), (85, 503)])
def test_a_disk_that_is_nearly_full_fails_its_check(
    test_client: TestClient, monkeypatch, used, answer
) -> None:
    monkeypatch.setattr(
        "src.core.setup.shutil.disk_usage", lambda _path: Disk(100, used, 100 - used)
    )
    assert test_client.get("/health/disk").status_code == answer


def test_non_existent_route(test_client: TestClient) -> None:

    response: Response = test_client.get("/non_existent_route")
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json() == {"detail": "Not Found"}
