from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'twiggy.db').as_posix()}"
    jwt_secret: str = "dev-only-insecure-secret-change-me"
    token_ttl_minutes: int = 60 * 24
    confirmation_ttl_minutes: int = 5
    frontend_origin: str = "http://localhost:5173"
    commerce_api_url: str = "http://localhost:8000"
    mcp_public_url: str = "http://localhost:8000/mcp"
    llm_provider: str = "rules"
    llm_model: str = ""
    llm_api_key: str = ""
    data_dir: str = str(PROJECT_ROOT / "data" / "import" / "twiggy_genie_v1")
    rate_limit_per_minute: int = 120
    enable_eval_token: bool | None = None
    chat_turn_timeout_seconds: int = 90
    trusted_proxy_hops: int = 0
    travel_speed_kmh: float = 22.0
    travel_overhead_minutes: int = 5
    fallback_travel_minutes: int = 20
    order_fee_paise: int = 0
    simulator_placed_seconds: int = 60
    simulator_accepted_seconds: int = 120
    simulator_preparing_seconds: int = 180
    simulator_out_for_delivery_seconds: int = 300

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}

    @property
    def eval_token_enabled(self) -> bool:
        if self.enable_eval_token is not None:
            return self.enable_eval_token
        return not self.is_production


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
