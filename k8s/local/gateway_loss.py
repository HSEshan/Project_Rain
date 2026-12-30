"""Take a gateway away while people are chatting, and count what it cost them.

    python k8s/local/gateway_loss.py            # as a scale-down or release does
    python k8s/local/gateway_loss.py --crash    # killed, with no chance to finish

Seeds `loadtest_*` accounts, runs `reconnect_load.py` in a pod, deletes one
gateway pod in the middle, and removes the accounts again.
"""

import argparse
import pathlib
import subprocess
import sys
import threading

LOAD = pathlib.Path(__file__).resolve().parents[2] / "backend" / "tests" / "load"
KUBECTL = ["kubectl", "--context", "kind-rain", "-n", "rain"]
POD = "load-client"


def kubectl(*command: str, **kwargs) -> str:
    return subprocess.run(
        [*KUBECTL, *command], check=True, stdout=subprocess.PIPE, encoding="utf-8", **kwargs
    ).stdout


def seed(*command: str) -> str:
    source = (LOAD / "seed.py").read_text(encoding="utf-8")
    return kubectl("exec", "-i", "deployment/rest-api", "--", "python", "-", *command, input=source)


def copy_in(name: str, text: str) -> None:
    kubectl("exec", "-i", POD, "--", "sh", "-c", f"cat > /tmp/{name}", input=text)


def remove(gateway: str) -> None:
    print(f"removing {gateway}", flush=True)
    kubectl("delete", gateway, "--wait=false")


def crash(gateway: str) -> None:
    """Even `kubectl delete --force` lets it say goodbye. Its node can kill it."""
    print(f"killing {gateway}", flush=True)
    where = "jsonpath={.spec.nodeName} {.status.containerStatuses[0].containerID}"
    node, container = kubectl("get", gateway, "-o", where).split()
    container = container.removeprefix("containerd://")
    subprocess.run(
        ["docker", "exec", node, "crictl", "stop", "--timeout", "0", container], check=True
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=400)
    ap.add_argument("--hold", type=int, default=30)
    ap.add_argument("--interval", type=float, default=5, help="seconds between a user's messages")
    ap.add_argument("--crash", action="store_true")
    ap.add_argument("--no-resend", action="store_true", help="see reconnect_load.py")
    args = ap.parse_args()

    kubectl("delete", "pod", POD, "--ignore-not-found", "--grace-period=1")
    kubectl(
        "run",
        POD,
        "--image=rain/ws-gateway:dev",
        "--restart=Never",
        "--command",
        "--",
        "sleep",
        "900",
    )
    try:
        seed("seed", str(args.users), "20")
        kubectl("wait", "--for=condition=Ready", f"pod/{POD}", "--timeout=60s")
        copy_in("tokens.json", seed("tokens", str(args.users)))
        copy_in("load.py", (LOAD / "reconnect_load.py").read_text(encoding="utf-8"))
        client = subprocess.Popen(
            [
                *KUBECTL,
                "exec",
                POD,
                "--",
                "python",
                "/tmp/load.py",
                "--tokens",
                "/tmp/tokens.json",
                "--url",
                "ws://edge/ws",
                "--origin",
                "http://localhost:8090",
                "--hold",
                str(args.hold),
                "--interval",
                str(args.interval),
                *(["--no-resend"] if args.no_resend else []),
            ],
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        if client.stdout.readline().strip() != "CONNECTED":
            print(client.stdout.read())
            return 1
        gateway = kubectl(
            "get",
            "pod",
            "-l",
            "app=ws-gateway",
            "--sort-by=.metadata.creationTimestamp",
            "-o",
            "name",
        ).split()[0]  # the oldest: a new one may hold nobody yet
        threading.Timer(args.hold / 3, crash if args.crash else remove, [gateway]).start()
        print(client.stdout.read())
        return client.wait()
    finally:
        kubectl("delete", "pod", POD, "--grace-period=1", "--wait=false")
        seed("cleanup")


if __name__ == "__main__":
    sys.exit(main())
