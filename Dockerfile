FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.31 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

# 스케줄러 예측 모델 시험 끼움(app/entrypoints/scheduler/forecast.py)이 쓰는 패키지와 CPU torch.
# 루트 lock 밖에서 같은 venv 에 얹는다 — 실행은 전부 `uv run --no-sync` 라 지워지지 않는다.
# 위 uv 0.5.31 에는 `--torch-backend` 가 없어 CPU 판 torch 를 PyTorch CPU 색인에서 먼저 받는다.
COPY packages/greengorae-forecast ./packages/greengorae-forecast
RUN uv pip install --no-cache --python .venv/bin/python --index-url https://download.pytorch.org/whl/cpu torch==2.11.0 \
    && uv pip install --no-cache --python .venv/bin/python ./packages/greengorae-forecast

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "uv run --no-sync alembic upgrade head && exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port 8000 --access-log"]
