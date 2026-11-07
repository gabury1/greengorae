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

# 람다 런타임 클라이언트. 같은 이미지를 람다가 CMD 만 바꿔 쓴다 —
# `/app/.venv/bin/python -m awslambdaric app.entrypoints.<워커>.lambda_handler.handler`.
# 앱 · 워커는 import 하지 않는다(핸들러 모듈도 이것 없이 import 된다). 위 예측 패키지처럼 lock 밖에서 얹는다.
RUN uv pip install --no-cache --python .venv/bin/python awslambdaric==4.2.3

COPY . .

# 람다는 root 가 아닌 사용자로 돈다. 빌드 맥락의 파일이 0600 이면(만든 쪽 umask) 그 사용자가 못 읽어 init 이
# 실패한다. 모두에게 읽기(디렉터리와 실행 파일은 들어가기 · 실행)가 없는 것만 고쳐, 이미 맞는 venv 파일이
# 새 층에 다시 실리지 않게 한다.
RUN find /app \( \( -type d ! -perm -a+rx \) -o \( -type f ! -perm -a+r \) -o \( -type f -perm /u+x ! -perm -a+x \) \) \
        -exec chmod a+rX {} +

EXPOSE 8000

# 스키마 올리기는 `TEMPIO_MIGRATE_ON_START=false` 로 끈다(기본은 돈다). 끄면 배포가 앱을 올리기 전에
# `uv run --no-sync python -m app.entrypoints.migrate` 를 한 번 부른다.
CMD ["sh", "-c", "uv run --no-sync python -m app.entrypoints.migrate --on-start && exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port 8000 --access-log"]
