"""Rain on a Kubernetes cluster on this PC, at http://localhost:8090.

    python k8s/local/up.py              # create what is missing, build, deploy
    python k8s/local/up.py --no-build   # deploy the images already built
    kind delete cluster --name rain     # remove all of it

Each step is a command you could type yourself, and is printed before it runs.
Needs Docker, kind and kubectl.
"""

import pathlib
import secrets
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KUBECTL = ["kubectl", "--context", "kind-rain", "-n", "rain"]

OURS = {
    # image: (folder it is built from, Dockerfile)
    "rain/rest-api:dev": ("backend", "backend/rest_api/Dockerfile.prod"),
    "rain/ws-gateway:dev": ("backend", "backend/ws_gateway/Dockerfile.prod"),
    "rain/frontend:dev": ("frontend", "frontend/Dockerfile.prod"),
}
DEPLOYMENTS = ("rest-api", "ws-gateway", "worker", "frontend")


def run(*command: str, check: bool = True) -> subprocess.CompletedProcess:
    print("\n$", " ".join(command), flush=True)
    return subprocess.run(command, cwd=ROOT, check=check)


def write_secrets() -> None:
    """Once. New ones would not match the password Postgres was set up with."""
    path = HERE / "secrets.env"
    if path.exists():
        return
    names = ("POSTGRES_PASSWORD", "SECRET_KEY", "LIVEKIT_API_SECRET")
    path.write_text("".join(f"{name}={secrets.token_hex(32)}\n" for name in names))
    print(f"wrote {path}")


def load_images() -> None:
    """The nodes have their own image store, separate from this PC's.

    Through a file, because `kind load docker-image` fails with "content digest
    not found" when Docker Desktop keeps images in containerd.
    """
    with tempfile.TemporaryDirectory() as folder:
        archive = str(pathlib.Path(folder) / "images.tar")
        run("docker", "save", "--platform", "linux/amd64", "-o", archive, *OURS)
        run("kind", "load", "image-archive", archive, "--name", "rain")


def main() -> None:
    write_secrets()
    clusters = subprocess.run(
        ["kind", "get", "clusters"], capture_output=True, text=True, check=True
    )
    if "rain" not in clusters.stdout.split():
        run("kind", "create", "cluster", "--config", "k8s/local/kind.yaml", "--wait", "120s")

    if "--no-build" not in sys.argv:
        for image, (folder, dockerfile) in OURS.items():
            run("docker", "build", "-t", image, "-f", dockerfile, folder)
    load_images()

    existed = run(*KUBECTL, "get", "deployment/rest-api", check=False).returncode == 0
    # A finished Job cannot be changed, only replaced
    run(*KUBECTL, "delete", "job", "prepare", "--ignore-not-found")
    run(*KUBECTL, "apply", "-k", "k8s/local")
    run("kubectl", "--context", "kind-rain", "apply", "-k", "k8s/metrics")
    if existed:
        # The tag is always `dev`, so Kubernetes cannot tell that the image changed
        run(*KUBECTL, "rollout", "restart", *(f"deployment/{name}" for name in DEPLOYMENTS))
    run(*KUBECTL, "wait", "--for=condition=complete", "job/prepare", "--timeout=180s")
    for name in (*DEPLOYMENTS, "livekit", "edge"):
        run(*KUBECTL, "rollout", "status", f"deployment/{name}", "--timeout=180s")
    run(*KUBECTL, "get", "pods", "-o", "wide")
    print("\nRain is at http://localhost:8090")


if __name__ == "__main__":
    main()
