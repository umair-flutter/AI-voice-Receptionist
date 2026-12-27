"""Application settings, loaded from environment variables / .env."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    app_env: str = "development"  # development | production
    public_base_url: str = "http://localhost:8000"  # public https URL Vapi/Twilio can reach
    dashboard_url: str = "http://localhost:3000"
    database_url: str = "sqlite:///./receptionist.db"  # Supabase: postgresql+psycopg://...
    default_business_id: str = "bright-smile-dental"
    seed_demo: bool = True  # create the Bright Smile Dental demo business on first start
    log_level: str = "INFO"

    # --- Security ---
    vapi_webhook_secret: str = ""  # must match the "secret" set on the Vapi server URL
    dashboard_api_key: str = ""  # the Next.js dashboard sends this as X-API-Key
    cron_secret: str = ""  # sent as X-Cron-Secret to /jobs/*
    signing_secret: str = "change-me"  # HMAC key for OAuth state links

    # --- Vapi ---
    vapi_api_key: str = ""  # private key, used for outbound calls + setup script
    vapi_api_base: str = "https://api.vapi.ai"
    vapi_model_provider: str = "openai"  # openai | anthropic | ...
    vapi_model: str = "gpt-4o"
    vapi_voice_provider: str = "11labs"
    vapi_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    vapi_voice_model: str = "eleven_turbo_v2_5"
    vapi_transcriber_provider: str = "deepgram"
    vapi_transcriber_model: str = "nova-3"

    # --- Twilio ---
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_validate_signature: bool = True

    # --- Google Calendar OAuth (one Google Cloud OAuth client for all businesses) ---
    google_client_id: str = ""
    google_client_secret: str = ""

    # --- Cal.com ---
    calcom_api_base: str = "https://api.cal.com/v2"
    calcom_placeholder_email_domain: str = "noemail.invalid"

    # --- Email (Resend first, SMTP second, console fallback) ---
    email_from: str = "AI Receptionist <receptionist@example.com>"
    resend_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""

    # --- Background jobs ---
    enable_scheduler: bool = False  # run reminder job in-process every N seconds
    scheduler_interval_seconds: int = 300

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
