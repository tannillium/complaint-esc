"""Central settings: reads .env and config/models.yaml once."""
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://localhost:5432/complaintesc"
    models_config_path: Path = ROOT / "config" / "models.yaml"
    # Shared secret the company's chatbot sends in the X-Webhook-Secret header.
    webhook_secret: str = "dev-secret-change-me"
    # The React dev server (step 6) runs on another port, so the browser needs CORS.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Load the ~1 GB text models at startup so the first message isn't slow.
    warm_models: bool = True

    @property
    def models(self) -> dict:
        return yaml.safe_load(self.models_config_path.read_text())


@lru_cache
def get_settings() -> Settings:
    return Settings()
