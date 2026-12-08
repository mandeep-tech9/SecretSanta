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
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "hr@tech9labs.com"
    smtp_use_ssl: bool = False
    smtp_starttls: bool = True
    rate_limit_admin: str = "30/minute"
    rate_limit_otp: str = "5/minute"
    secret_key: str = "replace-with-a-long-random-secret"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
