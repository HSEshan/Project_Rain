import os

from libs.origins import DEFAULT_ALLOWED_ORIGINS, parse_origins
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Set by the compose files. Decides the name of the access cookie.
    ENVIRONMENT: str = "development"

    REDIS_HOST: str
    REDIS_PORT: int
    REDIS_DB: int

    BATCH_SIZE: int
    BATCH_INTERVAL_MS: int

    # Ceiling on events waiting to be persisted and published. Defaulted so an
    # env file written before this existed still boots. Reaching it means the
    # batch loop is not draining — almost always a slow or unreachable Postgres
    # — and producers wait rather than growing the process without limit.
    MAX_PENDING_EVENTS: int = 10_000
    # Most websockets this gateway holds at once; past it a connect is closed
    # with 1013. 0 (the default, so no env file needs it) derives the number
    # from the open-file limit, leaving room for everything else that needs a
    # descriptor; negative turns it off. `core/capacity.py`.
    MAX_OPEN_SOCKETS: int = 0
    # Where to report the number of open sockets, for autoscaling; 0 is nowhere
    # (`core/metrics.py`). Never a port the edge forwards to.
    METRICS_PORT: int = 0
    # Off only in the dev compose file, for the e2e suite
    RATE_LIMIT_ENABLED: bool = True

    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    POSTGRES_HOST: str
    POSTGRES_PORT: str

    SECRET_KEY: str
    ALGORITHM: str

    # Pages that may open a socket with the access cookie, comma-separated. The
    # app's own origin must be listed, or every browser is refused. rest_api
    # reads the same setting; give both the same value (libs.origins).
    CORS_ALLOWED_ORIGINS: str = DEFAULT_ALLOWED_ORIGINS

    @property
    def allowed_origins(self) -> list[str]:
        return parse_origins(self.CORS_ALLOWED_ORIGINS)

    @property
    def ASYNC_DB_URL(self):
        return f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    model_config = SettingsConfigDict(env_file=".env")


def get_settings() -> Settings:
    environment = os.getenv("ENVIRONMENT", "development")
    env_file = f"{environment}.env"
    return Settings(_env_file=env_file, _env_file_encoding="utf-8")


settings = get_settings()
