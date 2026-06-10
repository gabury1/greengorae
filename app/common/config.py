from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    mqtt_broker_host: str = "localhost"
    mqtt_broker_port: int = 1883
    database_url: str = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
    api_key: str = ""  # 빈 문자열이면 인증 안 함
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 60
    join_store_token_ttl_minutes: int = 10
    enable_dev_auth_token: bool = False
    enable_dev_dashboard_auth: bool = False
    invite_code_hash_secret: str = ""
    supabase_project_url: str = ""
    supabase_anon_key: str = ""
    supabase_jwt_issuer: str = ""
    supabase_jwt_audience: str = "authenticated"

    class Config:
        env_prefix = "TEMPIO_"
        env_file = ".env"
