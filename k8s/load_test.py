"""Many people chatting on a cluster, from several pods, as one result.

    python k8s/load_test.py --users 1000 --pods 5                              # on this PC
    python k8s/load_test.py --context rain-loadtest --users 5000 --pods 2      # rented

Each pod runs `backend/tests/load/ws_load.py` with its share of the users, whole
rooms only, through the edge. Several, because one process costs as much CPU as
the gateways it tests, and one address has about 28,000 ports. Percentiles
cannot be averaged, so the worst pod's are given.

Exits 1 if a message was lost or repeated, or if anyone was refused or dropped.
"""

import argparse
import json
import pathlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

LOAD = pathlib.Path(__file__).resolve().parents[1] / "backend" / "tests" / "load"


class Cluster:
    def __init__(self, context: str) -> None:
        self.kubectl = ["kubectl", "--context", context, "-n", "rain"]

    def run(self, *command: str, check: bool = True, **kwargs) -> str:
        return subprocess.run(
            [*self.kubectl, *command],
            check=check,
            stdout=subprocess.PIPE,
            encoding="utf-8",
            **kwargs,
        ).stdout

    def seed(self, *command: str) -> str:
        source = (LOAD / "seed.py").read_text(encoding="utf-8")
        return self.run(
            "exec", "-i", "deployment/rest-api", "--", "python", "-", *command, input=source
        )

    def start_pod(self, name: str) -> None:
        """With the gateway's image, which has `websockets`. On the machines set
        aside for it, where there are any."""
        image = self.run(
            "get",
            "deployment/ws-gateway",
            "-o",
            "jsonpath={.spec.template.spec.containers[0].image}",
        )
        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": name, "labels": {"app": "load"}},
            "spec": {
                "restartPolicy": "Never",
                "terminationGracePeriodSeconds": 1,
                "tolerations": [{"key": "role", "value": "load", "effect": "NoSchedule"}],
                "affinity": {
                    "nodeAffinity": {
                        "preferredDuringSchedulingIgnoredDuringExecution": [
                            {
                                "weight": 100,
                                "preference": {
                                    "matchExpressions": [
                                        {"key": "role", "operator": "In", "values": ["load"]}
                                    ]
                                },
                            }
                        ]
                    }
                },
                "containers": [
                    {
                        "name": "load",
                        "image": image,
                        "command": ["sleep", "7200"],
                        "resources": {"requests": {"cpu": "500m", "memory": "256Mi"}},
                    }
                ],
            },
        }
        self.run("apply", "-f", "-", input=json.dumps(pod))

    def put(self, pod: str, name: str, text: str) -> None:
        self.run("exec", "-i", pod, "--", "sh", "-c", f"cat > /tmp/{name}", input=text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default="kind-rain")
    ap.add_argument("--users", type=int, default=1000)
    ap.add_argument("--room", type=int, default=20, help="people in each room")
    ap.add_argument("--pods", type=int, default=5)
    ap.add_argument(
        "--ramp", type=float, default=100, help="new connections per second, all pods together"
    )
    ap.add_argument("--hold", type=float, default=30)
    ap.add_argument("--interval", type=float, default=30, help="seconds between a user's messages")
    ap.add_argument("--out", help="write the result here as JSON")
    args = ap.parse_args()
    share = args.users // args.pods
    if share * args.pods != args.users or share % args.room:
        ap.error(
            f"each pod needs whole rooms: --users must be --pods times a multiple of {args.room}"
        )

    cluster = Cluster(args.context)
    pods = [f"load-{n}" for n in range(args.pods)]
    cluster.run("delete", "pod", "-l", "app=load", "--ignore-not-found")
    try:
        for pod in pods:
            cluster.start_pod(pod)
        cluster.seed("seed", str(args.users), str(args.room))
        accounts = json.loads(cluster.seed("tokens", str(args.users)))
        cluster.run("wait", "--for=condition=Ready", "pod", "-l", "app=load", "--timeout=180s")
        client = (LOAD / "ws_load.py").read_text(encoding="utf-8")

        def play(number: int) -> dict:
            pod = pods[number]
            cluster.put(
                pod, "tokens.json", json.dumps(accounts[number * share : (number + 1) * share])
            )
            cluster.put(pod, "load.py", client)
            output = cluster.run(
                "exec",
                pod,
                "--",
                "python",
                "/tmp/load.py",
                "--tokens",
                "/tmp/tokens.json",
                "--url",
                "ws://edge/ws",
                "--users",
                str(share),
                "--ramp",
                str(args.ramp / args.pods),
                "--hold",
                str(args.hold),
                "--interval",
                str(args.interval),
                "--check",
                "--max-p50",
                "1000",
                "--out",
                "/tmp/result.json",
                check=False,
            )
            result = json.loads(cluster.run("exec", pod, "--", "cat", "/tmp/result.json"))
            result["problems"] = [line for line in output.splitlines() if line.startswith("FAIL")]
            return result

        with ThreadPoolExecutor(args.pods) as together:
            results = list(together.map(play, range(args.pods)))
        gateways = cluster.run(
            "get", "deployment/ws-gateway", "-o", "jsonpath={.status.readyReplicas}"
        )
    finally:
        cluster.run("delete", "pod", "-l", "app=load", "--wait=false")
        cluster.seed("cleanup")

    def worst(name: str) -> float | None:
        return max(
            (r["steady_ms"][name] for r in results if r["steady_ms"][name] is not None),
            default=None,
        )

    summary = {
        "users": args.users,
        "connected": sum(r["connected"] for r in results),
        "dropped": sum(r["dropped_during_run"] for r in results),
        "sent": sum(r["sent"] for r in results),
        "delivered": sum(r["received"] for r in results),
        "deliveries_per_s": round(sum(r["steady_samples"] for r in results) / args.hold),
        "worst_pod_ms": {name: worst(name) for name in ("p50", "p95", "p99", "max")},
        "gateways_at_the_end": int(gateways or 0),
        "problems": [problem for r in results for problem in r["problems"]],
    }
    print(json.dumps(summary, indent=2))
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(summary, indent=2))
    return 1 if summary["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
