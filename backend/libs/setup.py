from setuptools import find_packages, setup

setup(
    name="libs",
    version="0.2.0",
    packages=find_packages(),
    install_requires=[
        "pydantic==2.11.7",
        "pydantic-settings==2.9.1",
        "pydantic_core==2.33.2",
        "structlog==25.4.0",
        "orjson==3.11.6",
    ],
    extras_require={
        # `libs.db` only
        "db": [
            "SQLAlchemy==2.0.43",
            "asyncpg==0.30.0",
            "greenlet==3.2.4",
            "alembic==1.16.4",
        ],
    },
    python_requires=">=3.12.4",
)
