# Rain on Kubernetes

The live site runs on Docker Compose on one small server. These files run the same images as several copies that grow
and shrink with load, first on a cluster on one PC (kind), later on a rented one for a load test.

| Folder | What |
|---|---|
| `base/` | Rain: one file per service, plus `prepare.yaml` (migrates once per release) and `autoscale.yaml` |
| `local/` | What only the PC has: the kind cluster, Postgres, Redis, settings, and the scripts |
| `aws/` | The rented cluster for the load test: Terraform, `up.py`, `down.py`. Not used yet |
| `metrics/` | What autoscaling reads: metrics-server, Prometheus and its adapter |

## Run it

Needs Docker, [kind](https://kind.sigs.k8s.io) and kubectl.

```sh
python k8s/local/up.py                              # about 3 minutes the first time; then http://localhost:8090
RAIN_STACK=k8s python backend/tests/e2e/smoke.py    # the end-to-end test, against the cluster
python k8s/load_test.py --users 1000                # how fast, and is anything lost
python k8s/local/gateway_loss.py                    # remove a gateway while 400 people chat; --crash kills it
kind delete cluster --name rain                     # remove everything, data included
```

`up.py` prints each command before it runs it. They are the ones to learn.

## Look around

Set the defaults once, and the rest is short:

```sh
kubectl config use-context kind-rain
kubectl config set-context --current --namespace rain

kubectl get pods -o wide                # what runs, and on which node
kubectl get hpa -w                      # the autoscaler: load now / target, and copies
kubectl logs deployment/worker -f
kubectl describe pod POD                # why one will not start: read the events at the end
kubectl exec -it postgres-0 -- psql -U superuser devdb
kubectl top pods                        # CPU and memory
```

Things to try: delete a pod and watch it come back (`kubectl delete pod POD`), release again without anyone noticing
(`kubectl rollout restart deployment/rest-api`), undo it (`kubectl rollout undo deployment/rest-api`; not
after a release that changed the database, which older code refuses to start on).

## How it differs from the server

- **Migrations and the demo reset are a job.** On the server the API does both when it starts. With several copies,
  each new one would reset the demo under its visitor, so `PREPARE_ON_START=false` and the API waits for the job.
- **Two workers.** One holds a lock in Postgres and sends events, the other waits for it.
- **Caddy is the way in**, not an Ingress: the same routes as the server in one place, and no controller to install.
- **Gateways scale on open sockets, not CPU.** A socket stays where it was opened, so a new gateway takes no load off
  a busy one. It has to exist before people arrive.
- **Calls connect but carry no sound or picture** on the local cluster: that needs a UDP port it does not publish.

## Measured on one PC (2026-12-26)

`python k8s/load_test.py`: rooms of 20, through the edge, up to 6 gateways. No message was lost or repeated.

| People | Messages a second | Deliveries a second | Median | 95% within |
|---|---|---|---|---|
| 1,000 | 200 | 4,000 | 19 ms | 31 ms |
| 2,000 | 500 | 10,000 | 26 ms | 48 ms |
| 2,000, rooms of 4 | 1,700 | 6,700 | 34 ms | 77 ms |

It found the first limit too: Caddy needs about 0.12 MB of memory for each open socket, and its 256 MB ran out before
2,000 people. The server had given it half of that.

### Losing a gateway

Rooms of 20, everyone sending, one gateway taken away in the middle.

| | Before | After |
|---|---|---|
| Messages lost, gateway killed (about 390 a second) | 5 of 5,828 | 0 of 5,854 |
| Messages posted twice | 0 | 0 |

Everyone was back within three seconds. What changed is that the browser sends again what it never saw come back (`frontend/src/shared/unseenMessages.ts`), and
the gateway ignores a message it already has.

800 people connecting took the gateways from 2 to 6 in about 25 seconds, and 24 clients asking the API as fast as they
could took it from 2 to 6 in about 50. Neither dropped anyone.
