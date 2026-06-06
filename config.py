from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    mqtt_broker_host: str = "localhost"
    mqtt_broker_port: int = 1883
    db_path: str = "tempio.db"
    database_url: str = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
    api_key: str = ""  # 빈 문자열이면 인증 안 함

    class Config:
        env_prefix = "TEMPIO_"
        env_file = ".env"
