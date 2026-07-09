FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.31 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

# greengorae-control이 private git 의존성이라 uv sync 시 clone에 git + ssh 필요.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
# private git 의존성 인증 = SSH agent(build secret). BuildKit `--mount=type=ssh`로
# 빌드 시점에만 agent를 붙이고 이미지 레이어엔 키가 안 남는다.
#   - CI:   greengorae-control read-only deploy key를 ssh-agent에 로드 (buildx --ssh default)
#   - 로컬: 개발자 개인 github ssh 키 (org 멤버면 접근됨, docker compose build.ssh=default)
# uv.lock의 https git URL을 ssh로 리라이트해 clone.
RUN --mount=type=ssh sh -eu -c '\
    mkdir -p -m 0700 ~/.ssh; \
    ssh-keyscan -t ed25519,rsa github.com >> ~/.ssh/known_hosts 2>/dev/null; \
    export GIT_CONFIG_GLOBAL=/tmp/gc; \
    git config --file "$GIT_CONFIG_GLOBAL" url."git@github.com:".insteadOf "https://github.com/"; \
    uv sync --frozen --no-dev; \
    rm -f "$GIT_CONFIG_GLOBAL"'

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "uv run --no-sync alembic upgrade head && exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port 8000 --access-log"]
