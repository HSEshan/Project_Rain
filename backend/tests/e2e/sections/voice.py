"""Joining a call, judged by LiveKit itself."""

import subprocess

import stack
from harness import register, run_probe


def livekit_credentials():
    """Read the SFU key pair out of the running rest_api container.

    The voice probe has to sign LiveKit webhooks and server-API calls, and
    rest_api is where that secret already lives — better than teaching the
    smoke test to parse env files it does not own.
    """
    try:
        result = subprocess.run(
            stack.exec_in("rest_api", "printenv"),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return None
    env = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    secret = env.get("LIVEKIT_API_SECRET")
    return {"key": env.get("LIVEKIT_API_KEY", "devkey"), "secret": secret} if secret else None


def sfu(w):
    print("== voice (livekit sfu) ==")
    livekit = livekit_credentials()
    if not livekit:
        print("  SKIP  voice probe (LIVEKIT_API_SECRET not set on rest_api)")
    else:
        run_probe(
            "voice_probe.py",
            {
                "alice": register("v_alice"),
                "bob": register("v_bob"),
                "carol": register("v_carol"),
                "livekit": livekit,
            },
            "voice probe",
        )
