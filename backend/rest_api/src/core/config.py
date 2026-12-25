import logging
import os
from enum import Enum
from pathlib import Path
from typing import Literal

from libs.event.shards import (
    DEFAULT_NUM_SHARDS,
    LEGACY_SHARD_COUNT_ENV,
    SHARD_COUNT_ENV,
)
from libs.origins import DEFAULT_ALLOWED_ORIGINS, parse_origins
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ENVIRONMENT(Enum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class SettingsFactory(BaseSettings):

    ENVIRONMENT: ENVIRONMENT
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    POSTGRES_HOST: str
    POSTGRES_PORT: str
    SECRET_KEY: str
    ALGORITHM: str
    BCRYPT_ROUNDS: int
    DOCS: bool

    REDIS_HOST: str = "redis"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0

    # Sessions (Phase 15). The access token was 300 minutes because it was the
    # whole session: there was nothing to renew it with, so its lifetime and
    # the user's patience were the same number. With rotation behind it, its
    # lifetime is only the window in which a stolen access token still works —
    # it is a bearer token in a cookie JavaScript can read. Ending its session
    # stops it at once (`libs.sessions`), so the hour bounds a theft nobody has
    # noticed, and how long a sign-out can be ignored while Redis is down. Long
    # enough that a client whose refresh briefly fails is not thrown out over it.
    ACCESS_TOKEN_MINUTES: int = 60
    # How long a sign-in lasts in total. A rotated token inherits the expiry of
    # the one it replaces rather than extending it, so this is an absolute cap
    # on the session and not an idle timeout: 30 days after signing in, you
    # sign in again. Make it sliding by giving the successor a fresh expiry in
    # `AuthService.rotate_session`, and know that you are choosing a session
    # that never ends on its own.
    REFRESH_TOKEN_DAYS: int = 30
    # A token presented within this many seconds of being rotated away is
    # treated as a duplicate request rather than as theft. Two tabs waking up
    # together is the ordinary cause; see the reasoning in `rotate_session`.
    REFRESH_REUSE_GRACE_SECONDS: int = 15

    # How events reach the gateways, which listen to both. Set in the compose
    # files, the same for rest_api and worker. "streams" goes with Phase 26 E5.
    FANOUT: Literal["streams", "pubsub"] = "pubsub"

    # Realtime publishing. This must equal the gateway's and the lease
    # manager's, or events land on shards nobody leases and are discarded in
    # silence. `NUM_STREAMS` is the deprecated spelling, still accepted so an
    # env file written before the rename keeps working (libs.event.shards).
    #
    # The default is the sharp edge: an env file that omits the line entirely
    # gets 16 while the rest of the deployment runs 2, and nothing looks wrong.
    # It stays because making it required turns a missing line into a
    # crash-loop on deploy. `register_shard_count` catches the disagreement at
    # startup instead, and `check_config.py` catches it before the deploy.
    NUM_SHARDS: int = Field(
        default=DEFAULT_NUM_SHARDS,
        validation_alias=AliasChoices(SHARD_COUNT_ENV, LEGACY_SHARD_COUNT_ENV),
    )

    # Demo account. Off by default so a fresh or private deployment does not
    # silently expose a tokenless login route; the seeder only runs when this
    # is on. See src/demo/.
    DEMO_ENABLED: bool = False

    # Voice (LiveKit SFU). The key/secret pair must match the one the livekit
    # container is started with — rest_api mints the join tokens. Defaulted so
    # that an env file written before voice existed still boots; the voice
    # endpoints return 503 while the secret is empty rather than minting
    # tokens nothing will accept.
    LIVEKIT_API_KEY: str = "devkey"
    LIVEKIT_API_SECRET: str = ""
    # Path the browser reaches LiveKit on, same origin as the app (Caddy
    # proxies it). Not a full URL: rest_api does not know the public host.
    LIVEKIT_PUBLIC_PATH: str = "/livekit"
    # How rest_api itself reaches it, inside the compose network
    LIVEKIT_INTERNAL_URL: str = "http://livekit:7880"
    # Lifetime of a voice join token, in seconds. It only has to cover joining:
    # LiveKit sends anyone connected a fresh one before theirs expires. Short,
    # because someone removed from a room can rejoin with the token they hold
    # until it does (src/voice/room_service.py).
    LIVEKIT_TOKEN_TTL_SECONDS: int = 10 * 60

    # Off only in the dev compose file: the e2e suite registers dozens of accounts
    # from one address. `tests/e2e/rate_limit_probe.py` runs with it on.
    RATE_LIMIT_ENABLED: bool = True

    # Uploaded images (Phase 19). `local` writes to MEDIA_ROOT, a volume Caddy
    # serves at /media; `s3` writes to S3_BUCKET, which CloudFront serves at
    # the same path (aws/). Either way the URL is `/media/{key}`, so nothing
    # outside src/media/storage.py knows which one is running. The defaults are
    # the local backend, so dev and the VPS need no new env lines and the dev
    # path never needs AWS credentials.
    STORAGE_BACKEND: str = "local"
    MEDIA_ROOT: str = "/data/media"
    S3_BUCKET: str = ""
    # Credentials are never configured here: boto3's default chain finds the
    # EC2 instance role. An access key in an env file is a key on a disk.
    S3_REGION: str = ""
    # The largest upload accepted, before re-encoding. The edge enforces a
    # slightly larger body limit (Caddyfile, nginx.conf.example) so the app's
    # readable 413 is what a person sees, not a proxy's.
    MAX_UPLOAD_BYTES: int = 8 * 1024 * 1024

    # Browser origins allowed to make credentialed cross-origin requests,
    # comma-separated. The app itself is same-origin (Caddy serves the page and
    # /api together), so here this only matters for a page on another origin.
    # ws_gateway reads the same setting; give both the same value.
    CORS_ALLOWED_ORIGINS: str = DEFAULT_ALLOWED_ORIGINS

    model_config = SettingsConfigDict(
        extra="ignore",
        env_file=".env",
        env_file_encoding="utf-8",
    )

    @property
    def cors_origins(self) -> list[str]:
        return parse_origins(self.CORS_ALLOWED_ORIGINS)

    @property
    def ASYNC_DB_URL(self):
        return f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"


def get_settings() -> SettingsFactory:
    logger = logging.getLogger(__name__)
    if not os.getenv("ENVIRONMENT"):
        logger.info("ENVIRONMENT is not set, defaulting to development")
        os.environ["ENVIRONMENT"] = "development"
    env_file = f"{os.environ["ENVIRONMENT"]}.env"

    # Load .env if exists, but don’t fail if missing
    if Path(env_file).exists():
        env_file_to_load = env_file
        logger.info(f"Loading {env_file}")
    elif Path(".env").exists():
        env_file_to_load = ".env"
        logger.info("Loading .env")
    else:
        env_file_to_load = None
        logger.info(f"No env file loaded")

    try:
        return SettingsFactory(_env_file=env_file_to_load, _env_file_encoding="utf-8")
    except Exception as e:
        logger.info(f"Error loading settings: {e}")
        raise


settings: SettingsFactory = get_settings()

# How long an ended session stays on the revocation list: a minute past the
# expiry of a token issued at the moment it ended.
REVOCATION_SECONDS = settings.ACCESS_TOKEN_MINUTES * 60 + 60
