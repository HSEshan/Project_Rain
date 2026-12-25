"""Tests for the root `check_config.py` ops script.

It is loaded by path rather than imported, because it lives at the repository
root on purpose: it has to run on the VPS with nothing installed.

    python -m unittest discover -s backend/tests/unit
"""

import importlib.util
import io
import os
import pathlib
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parents[3]


def load_checker():
    """A fresh module each time, since it accumulates failures in globals."""
    spec = importlib.util.spec_from_file_location(
        "check_config", ROOT / "check_config.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_deployment(directory, secret="s3cret", livekit_secret="lk",
                     gateway_origin="https://app.example", gateway_redis="redis"):
    files = {
        "rest_api": [
            f"SECRET_KEY={secret}",
            "ALGORITHM=HS256",
            "POSTGRES_USER=rain",
            "POSTGRES_PASSWORD=pw",
            "POSTGRES_DB=raindb",
            "REDIS_HOST=redis",
            "REDIS_PORT=6379",
            "REDIS_DB=0",
            "LIVEKIT_API_KEY=rainkey",
            f"LIVEKIT_API_SECRET={livekit_secret}",
            "CORS_ALLOWED_ORIGINS=https://app.example",
        ],
        "ws_gateway": [
            "SECRET_KEY=s3cret",
            "ALGORITHM=HS256",
            "POSTGRES_USER=rain",
            "POSTGRES_PASSWORD=pw",
            "POSTGRES_DB=raindb",
            f"REDIS_HOST={gateway_redis}",
            "REDIS_PORT=6379",
            "REDIS_DB=0",
            f"CORS_ALLOWED_ORIGINS={gateway_origin}",
        ],
        "postgres": [
            "POSTGRES_USER=rain",
            "POSTGRES_PASSWORD=pw",
            "POSTGRES_DB=raindb",
        ],
        "livekit": ["LIVEKIT_KEYS=rainkey: lk"],
    }
    for service, lines in files.items():
        (directory / f"{service}.env").write_text("\n".join(lines) + "\n")


class CheckConfig(unittest.TestCase):
    def run_checker(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            write_deployment(directory, **kwargs)
            cwd = os.getcwd()
            os.chdir(directory)
            try:
                checker = load_checker()
                out = io.StringIO()
                with redirect_stdout(out):
                    code = checker.main(["--prod"])
                return code, out.getvalue(), checker
            finally:
                os.chdir(cwd)

    def test_a_consistent_deployment_passes(self):
        code, output, _ = self.run_checker()
        self.assertEqual(code, 0, output)

    def test_different_redis_servers_fail(self):
        """Events would be published where no gateway listens."""
        code, output, checker = self.run_checker(gateway_redis="elsewhere")
        self.assertEqual(code, 1)
        self.assertTrue(any("REDIS_HOST" in f for f in checker.FAILURES), output)

    def test_different_browser_origins_fail(self):
        code, output, checker = self.run_checker(gateway_origin="https://old.example")
        self.assertEqual(code, 1)
        self.assertTrue(any("CORS_ALLOWED_ORIGINS" in f for f in checker.FAILURES), output)

    def test_a_mismatched_jwt_secret_fails(self):
        code, output, checker = self.run_checker(secret="different")
        self.assertEqual(code, 1)
        self.assertTrue(any("SECRET_KEY" in f for f in checker.FAILURES), output)

    def test_a_mismatched_livekit_secret_fails(self):
        code, output, checker = self.run_checker(livekit_secret="stale")
        self.assertEqual(code, 1)
        self.assertTrue(any("LIVEKIT" in f for f in checker.FAILURES), output)


if __name__ == "__main__":
    unittest.main()
