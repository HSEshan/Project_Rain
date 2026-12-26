"""Where the end-to-end tests run: Docker Compose, or the cluster in `k8s/local`.

    python backend/tests/e2e/smoke.py                      # Compose, localhost:8080
    RAIN_STACK=k8s python backend/tests/e2e/smoke.py       # kind, localhost:8090

Services keep their Compose names here (`ws_gateway`). Kubernetes does not allow
underscores in a name, so there it is `ws-gateway`.
"""

import os
import subprocess

K8S = os.environ.get("RAIN_STACK") == "k8s"
ORIGIN = "http://localhost:8090" if K8S else "http://localhost:8080"
# By number for kind, which listens on IPv4 only: Windows tries `localhost` as
# IPv6 first and spends two seconds on it, every request.
API = "http://127.0.0.1:8090/api" if K8S else ORIGIN + "/api"
KUBECTL = ["kubectl", "--context", "kind-rain", "-n", "rain"]
WORKERS = 2  # k8s/base/worker.yaml


def exec_in(service: str, *command: str) -> list[str]:
    """The command line that runs `command` inside one of the containers."""
    if not K8S:
        return ["docker", "compose", "exec", "-T", service, *command]
    kind = "statefulset" if service == "postgres" else "deployment"
    return [*KUBECTL, "exec", "-i", f"{kind}/{service.replace('_', '-')}", "--", *command]


def script(source: str) -> str:
    """A probe's source, with the names it can reach the services by."""
    if K8S:
        for service in ("rest_api", "ws_gateway"):
            source = source.replace(f"{service}:8000", f"{service.replace('_', '-')}:8000")
    return source


def crash_worker() -> None:
    """Without a chance to finish what it was doing."""
    if not K8S:
        _run("docker", "compose", "kill", "worker")
        return
    # Told to want none first, or Kubernetes starts new ones at once
    _run(*KUBECTL, "scale", "deployment/worker", "--replicas=0")
    _run(*KUBECTL, "delete", "pod", "-l", "app=worker", "--grace-period=0", "--force")


def start_worker() -> None:
    if not K8S:
        _run("docker", "compose", "start", "worker")
        return
    _run(*KUBECTL, "scale", "deployment/worker", f"--replicas={WORKERS}")


def worker_running() -> bool:
    if not K8S:
        listed = _run("docker", "compose", "ps", "--status", "running", "--services")
        return "worker" in listed.split()
    _run(*KUBECTL, "rollout", "status", "deployment/worker", "--timeout=60s")
    return True


def _run(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout
