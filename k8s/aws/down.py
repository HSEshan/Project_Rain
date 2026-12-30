"""Delete everything the load test rented, then look for anything left.

    python k8s/aws/down.py

Exits 1 if something with the project's tag is still there. Safe to run twice.
"""

import json
import pathlib
import subprocess
import sys

TERRAFORM = ["terraform", f"-chdir={pathlib.Path(__file__).resolve().parent / 'terraform'}"]


def main() -> int:
    region = (
        subprocess.run(
            [*TERRAFORM, "output", "-raw", "region"], capture_output=True, text=True
        ).stdout.strip()
        or "us-east-1"
    )
    # The automatic stop may have deleted the database already. Terraform reads
    # what is really there first, so that is not an error.
    subprocess.run([*TERRAFORM, "destroy"], check=True)

    # Terraform only knows what it made. Volumes, addresses and network cards can
    # be made by Kubernetes, and they carry the cluster's tag instead of ours.
    left = []
    for tag in ("Key=Project,Values=rain-loadtest", "Key=kubernetes.io/cluster/rain-loadtest"):
        found = subprocess.run(
            [
                "aws",
                "resourcegroupstaggingapi",
                "get-resources",
                "--region",
                region,
                "--tag-filters",
                tag,
                "--output",
                "json",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        left += [item["ResourceARN"] for item in json.loads(found)["ResourceTagMappingList"]]
    if not left:
        print("\nNothing left.")
        return 0
    print(
        "\nStill listed. AWS can list a deleted thing for a while: look at each, and run this again."
    )
    print("\n".join(sorted(set(left))))
    return 1


if __name__ == "__main__":
    sys.exit(main())
