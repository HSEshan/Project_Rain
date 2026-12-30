"""Put Rain on the rented cluster, after `terraform apply` has made it.

    cd k8s/aws/terraform && terraform apply
    python k8s/aws/up.py
    python k8s/load_test.py --context rain-loadtest --users 5000 --pods 2
    python k8s/aws/down.py          # the same day

Everything it makes is billed by the hour until `down.py` has run. Needs the aws
CLI signed in, Docker, kubectl and terraform.
"""

import json
import pathlib
import secrets
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONTEXT = "rain-loadtest"
KUBECTL = ["kubectl", "--context", CONTEXT]
IMAGES = {
    "rest-api": "backend/rest_api",
    "ws-gateway": "backend/ws_gateway",
    "frontend": "frontend",
}


def run(*command: str, **kwargs) -> subprocess.CompletedProcess:
    print("\n$", " ".join(command), flush=True)
    return subprocess.run(command, cwd=ROOT, check=True, **kwargs)


def terraform_outputs() -> dict[str, str]:
    """Not printed: the database password is one of them."""
    raw = subprocess.run(
        ["terraform", f"-chdir={HERE / 'terraform'}", "output", "-json"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {name: output["value"] for name, output in json.loads(raw).items()}


def write_generated(made: dict[str, str], tag: str) -> None:
    folder = HERE / "generated"
    folder.mkdir(exist_ok=True)
    values = {
        "SECRET_KEY": secrets.token_hex(32),
        "LIVEKIT_API_SECRET": secrets.token_hex(32),
        "POSTGRES_PASSWORD": made["postgres_password"],
    }
    (folder / "secrets.env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    images = "".join(
        f"  - {{ name: rain/{name}, newName: {made['registry']}/rain/{name}, newTag: {tag} }}\n"
        for name in IMAGES
    )
    (folder / "kustomization.yaml").write_text(
        "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nnamespace: rain\n"
        "resources: [../overlay]\n"
        f"images:\n{images}"
        "configMapGenerator:\n  - name: rain-config\n    behavior: merge\n    literals:\n"
        f"      - POSTGRES_HOST={made['postgres_host']}\n      - REDIS_HOST={made['redis_host']}\n"
        "secretGenerator:\n  - name: rain-secrets\n    envs: [secrets.env]\n"
    )


def main() -> None:
    made = terraform_outputs()
    region = ["--region", made["region"]]
    tag = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    run("aws", "eks", "update-kubeconfig", "--name", made["cluster"], "--alias", CONTEXT, *region)
    password = subprocess.run(
        ["aws", "ecr", "get-login-password", *region], check=True, capture_output=True, text=True
    ).stdout
    run(
        "docker",
        "login",
        "--username",
        "AWS",
        "--password-stdin",
        made["registry"],
        input=password,
        text=True,
    )
    for name, folder in IMAGES.items():
        image = f"{made['registry']}/rain/{name}:{tag}"
        context = "frontend" if name == "frontend" else "backend"
        run(
            "docker",
            "build",
            "--platform",
            "linux/amd64",
            "-t",
            image,
            "-f",
            f"{folder}/Dockerfile.prod",
            context,
        )
        run("docker", "push", image)

    write_generated(made, tag)
    run(*KUBECTL, "-n", "rain", "delete", "job", "prepare", "--ignore-not-found")
    run(*KUBECTL, "apply", "-k", "k8s/aws/generated")
    run(*KUBECTL, "apply", "-k", "k8s/metrics")
    run(*KUBECTL, "-n", "rain", "wait", "--for=condition=complete", "job/prepare", "--timeout=300s")
    for name in ("rest-api", "ws-gateway", "worker", "frontend", "edge"):
        run(*KUBECTL, "-n", "rain", "rollout", "status", f"deployment/{name}", "--timeout=300s")


if __name__ == "__main__":
    main()
