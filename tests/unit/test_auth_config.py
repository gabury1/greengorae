from app.common.config import Settings


def test_auth_settings_have_documented_defaults_and_separate_secrets():
    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
    )

    assert settings.jwt_secret_key == "jwt-secret"
    assert settings.invite_code_hash_secret == "invite-secret"
    assert settings.jwt_secret_key != settings.invite_code_hash_secret
    assert settings.jwt_algorithm == "HS256"
    assert settings.access_token_ttl_minutes == 15
    assert settings.refresh_token_ttl_days == 60
    assert settings.join_store_token_ttl_minutes == 10
