---
paths:
  - "k8s/**"
  - "backend/rest_api/src/prepare.py"
  - "backend/tests/e2e/stack.py"
---

# Kubernetes (local cluster, later the AWS test)

`k8s/README.md` has the commands and what differs from the server. Production stays on Compose.

- **Several copies of the API run.** Nothing in its startup may change shared data: that belongs in `src/prepare.py`,
  which the `prepare` job runs once per release (`PREPARE_ON_START=false`). The demo seed on start would have reset
  the demo under its visitor each time a pod was added.
- `smoke.py` reaches containers through `stack.py`, never `docker compose` directly, so it runs on both.
- No `replicas:` on a Deployment that `autoscale.yaml` scales, or every apply undoes the autoscaler.
- A Deployment gets `enableServiceLinks: false`: Kubernetes otherwise adds `REDIS_PORT=tcp://...` for the Service
  called redis.
- Requests for CPU, limits for memory only. The autoscaler's percentage is of the request.
- The metrics port (9100) is in no Service. `/ws/*` on the main port is public.

Traps:

- `kind load docker-image` fails here with "content digest not found". `up.py` goes through `docker save`.
- `localhost:8090` costs a non-browser client 2 s per request on Windows (IPv6 first). Use `127.0.0.1`.
- `kubectl delete pod --force` still stops the process politely. For a crash, `crictl stop --timeout 0` on the node.
