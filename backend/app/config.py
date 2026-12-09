from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "Tech9labs Secret Santa 2026"
    database_url: str = "postgresql+pg8000://secret_santa:secret-santa-local@localhost:5432/secret_santa"
    admin_email: str = "hr@tech9labs.com"
    admin_password: str = "CHANGE-THIS-STRONG-PASSWORD"
    company_domain: str = "tech9labs.com"
    event_name: str = "Tech9labs Secret Santa 2026"
    registration_deadline: str = "2026-12-18T18:00:00+05:30"
    frontend_origin: str = "http://localhost:5173"
    gift_budget: int = 500
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "hr@tech9labs.com"
    smtp_use_ssl: bool = False
    smtp_starttls: bool = True
    # HTTPS email providers (required on Cloudflare Workers). Blank = auto-detect.
    email_provider: str = ""
    ms_tenant_id: str = ""
    ms_client_id: str = ""
    ms_client_secret: str = ""
    resend_api_key: str = ""
    # giver:recipient pairs (email or employee code). Override with FIXED_PAIRS.
    fixed_pairs: str = (
        "saurabh@tech9labs.com:akshat.banthiya@tech9labs.com,"
        "komal.saini@tech9labs.com:varun.kumar@tech9labs.com,"
        "garima.tiwari@tech9labs.com:mandeep.singh@tech9labs.com"
    )
    rate_limit_admin: str = "30/minute"
    rate_limit_otp: str = "5/minute"
    secret_key: str = "replace-with-a-long-random-secret"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
