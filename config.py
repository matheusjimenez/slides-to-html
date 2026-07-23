from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    anthropic_text_model: str = "claude-sonnet-4-5"
    anthropic_vision_model: str = "claude-sonnet-4-5"

    # Overrides de modelo por agente. Vazio = herda anthropic_text_model/anthropic_vision_model
    # conforme o tipo da chamada (texto ou visão).
    model_brand_curator: str = ""
    model_design_system: str = ""
    model_ocr: str = "claude-haiku-4-5"
    model_content_strategist: str = "claude-haiku-4-5"
    model_designer: str = ""
    model_reviewer: str = ""
    model_brand_guardian: str = ""

    max_iterations: int = 3
    min_score: float = 9.0
    max_concurrent_slides: int = 2
    output_dir: Path = Path("output")
    upload_dir: Path = Path("output/uploads")
    max_upload_mb: int = 100

    enable_thinking: bool = True
    enable_thinking_reviewer: bool = False
    thinking_budget_tokens: int = 1024

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
