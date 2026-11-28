"""Process configuration supplied by the deployment environment."""

import json
import os
from dataclasses import dataclass, field

from .agent import ModelService
from .export_settings import ExportSettings


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    access_tokens: dict[str, str] = field(repr=False)
    model_service: ModelService | None = None
    exports: ExportSettings | None = None

    @classmethod
    def from_environment(cls) -> "Settings":
        database_url = os.environ.get("VIBECATIA_DATABASE_URL")
        if not database_url:
            raise RuntimeError("VIBECATIA_DATABASE_URL is required")
        tokens = json.loads(os.environ.get("VIBECATIA_ACCESS_TOKENS", "{}"))
        if not isinstance(tokens, dict) or not tokens or not all(
            isinstance(owner, str) and owner and isinstance(token, str) and len(token) >= 32
            for owner, token in tokens.items()
        ):
            raise RuntimeError("VIBECATIA_ACCESS_TOKENS must map identities to access tokens")
        if len(set(tokens.values())) != len(tokens):
            raise RuntimeError("Each identity must have a separate access token")
        return cls(database_url, tokens, ModelService.from_environment(), ExportSettings.from_environment())
