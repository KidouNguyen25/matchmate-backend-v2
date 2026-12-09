"""Opt-in browser CORS policy for the frontend integration."""

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


def load_cors_origins() -> tuple[str, ...]:
    raw = os.environ.get("CORS_ALLOWED_ORIGINS")
    if raw is None:
        env_path = Path(__file__).resolve().parents[2] / ".env"
        raw = dotenv_values(env_path).get("CORS_ALLOWED_ORIGINS") or ""

    origins = tuple(dict.fromkeys(origin.strip() for origin in raw.split(",") if origin.strip()))
    for origin in origins:
        try:
            parsed = urlsplit(origin)
            # Access port to reject malformed/out-of-range values as well.
            parsed.port
        except ValueError:
            raise ValueError("CORS_ALLOWED_ORIGINS must contain explicit HTTP(S) origins") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or "?" in origin
            or "#" in origin
            or "*" in origin
            or any(char.isspace() for char in origin)
            or parsed.netloc.endswith(":")
        ):
            raise ValueError("CORS_ALLOWED_ORIGINS must contain explicit HTTP(S) origins")
    return origins


def configure_cors(app: FastAPI) -> None:
    origins = load_cors_origins()
    if origins:
        # Registered after JWT so preflight and authentication errors receive CORS headers.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            expose_headers=["X-Request-ID", "Retry-After", "WWW-Authenticate"],
        )
