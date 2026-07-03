FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.31 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

# greengorae-control이 git 의존성(git+https)이라 uv sync 시 clone에 git 필요
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
# greengorae-control이 private git 의존성 → 빌드 시 gh 토큰을 secret으로 주입.
# 토큰은 임시 gitconfig(/tmp/gc)에만 쓰고 같은 RUN에서 삭제 → 이미지 레이어에 안 남음.
RUN --mount=type=secret,id=gh_token sh -eu -c '\
    export GIT_CONFIG_GLOBAL=/tmp/gc; \
    git config --file "$GIT_CONFIG_GLOBAL" url."https://x-access-token:$(cat /run/secrets/gh_token)@github.com/".insteadOf "https://github.com/"; \
    uv sync --frozen --no-dev; \
    rm -f "$GIT_CONFIG_GLOBAL"'

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "uv run --no-sync alembic upgrade head && exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port 8000 --access-log"]
