# 2026-06-06 DB schema implementation and handoff closeout

사용자 요청: 오늘 진행한 DB 스키마/Alembic/Docker 서버 기동 작업을 T-Gates 메모리에 정리하고, 해당 작업만 commit/push/PR로 올린 뒤 Slack 업무 채널에 장은수 멘션으로 작업 종료와 PR merge/새 branch 작업 요청을 전달한다.

작업 맥락: MVP DB 설계 확정 이후 Python 3.12 + uv 기반으로 백엔드 의존성 정리, Alembic 설정, TimescaleDB Postgres compose 서비스 추가, MVP 16개 테이블 migration 작성, Docker 서버 기동 검증, DB smoke test를 진행했다. 사용자가 이전 대화에서 확정한 결정은 app-generated UUID v7, timestamptz, created_at DB now(), updated_at app 갱신, text+check enum, 모든 FK ON DELETE NO ACTION, optional JSONB nullable/no default, 시계열 PK (time_column, id), members.withdrawn_at, nodes.name nullable, store_invitations.created_by_member_id nullable 등이다.

검증 결과: Docker Desktop daemon이 켜진 뒤 tempio-postgres, tempio-mosquitto, tempio-server가 모두 Up 상태로 올라갔다. Alembic migration은 compose 네트워크 내부에서 성공했고 DB에는 alembic_version 20260606_0001, 앱 테이블 16개, Timescale hypertable sensor_readings/device_status_logs/weather_readings가 생성됐다. scripts/db_schema_smoke.py는 컨테이너에서 db schema smoke test passed를 반환했다. curl http://localhost:8000/api/reports 는 200 OK와 빈 JSON 배열을 반환했다.

작업 중 발견/해결: host localhost:5432는 macOS 로컬 Postgres가 잡고 있어 Docker DB가 아니라 로컬 DB로 연결되는 문제가 있었다. 따라서 실제 검증은 compose 네트워크의 postgres:5432에서 수행했다. 서버 이미지에는 처음에 로컬 .venv가 들어가 uvicorn 실행 실패가 났고, .dockerignore를 추가해 해결했다. smoke test는 컨테이너에서 루트 config.py import path 문제가 있어 sys.path 보정으로 해결했다. web-app-db-design.md는 시계열 PK 설명이 이전 후보 문구로 남아 있어 migration과 맞게 수정했다.

남은 사실/다음 단계: Postgres 스키마와 Docker 실행은 완료됐지만 FastAPI 런타임 repository는 아직 main.py에서 SqliteRepository(settings.db_path)를 사용한다. 따라서 다음 구현 단계는 SQLAlchemy/Postgres repository 작성과 main.py DI 전환이다. 이번 commit/PR은 DB 스키마 구현, Alembic, uv/Docker 준비, 검증 도구까지로 범위를 제한한다. Makefile과 기존 AGENTS.md/타 세션 로그 등 무관 변경은 commit 대상에서 제외한다.
