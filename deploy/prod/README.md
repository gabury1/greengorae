# 운영 서버 설정 (tempio-core · `api` · `mqtt`)

개발(`deploy/dev/`)과 짝이다. **레포 안의 위치만 여기고, 서버에 놓이는 자리는 예전 그대로다.**
여기 파일들은 2026-10-04 운영 EC2 에서 바이트 그대로 옮겨 왔다(sha256 대조).

| 레포 | 서버 `~/tempio/` | 바뀌면 restart |
|---|---|---|
| `compose.prod.yaml` | `compose.prod.yaml` | — (배포의 `up server` 가 반영) |
| `Caddyfile` | `Caddyfile` | caddy |
| `mosquitto.conf` | `infra/mosquitto/config/mosquitto.conf` | mosquitto |
| (레포 루트 `server.env.example`, 키만) | `server.env` | — 배포가 건드리지 않는다. `sync-production-env.yml` 몫 |

- 배포(`ci-cd.yml` → `_deploy.yml` 의 `config_files`)는 서버 파일과 **바이트가 같으면 손대지 않는다.**
  다르면 원래 파일을 `<경로>.bak-<시각>` 으로 남기고 같은 inode 에 덮어쓴 뒤 그 서비스만 restart 한다.
  배포가 헬스·스모크에서 실패하면 롤백할 때 `.bak` 으로 되돌리고 다시 restart 한다.
- `compose.prod.yaml` 안의 상대 경로(`./Caddyfile`, `./infra/mosquitto/...`, `./server.env`, `./.secrets`)는
  **서버 `~/tempio` 기준**이다. 레포 안의 이 디렉터리 기준이 아니다 — 그래서 이 디렉터리에서
  `docker compose -f compose.prod.yaml config` 를 돌리면 경로가 안 맞는다.
- `compose.prod.yaml` 첫머리 주석의 「Caddyfile·mosquitto.conf 는 CI 가 건드리지 않는다」는 이제 옛말이다.
  첫 배포에서 서버 파일과 바이트를 맞추려고 일부러 고치지 않았다 — 다음에 compose 를 고칠 때 같이 고친다.
- `mosquitto.conf` 는 로컬 `infra/mosquitto/config/mosquitto.conf`(로컬 `compose.yaml` 이 쓴다)와 지금은 같지만
  따로 둔다. 로컬에서 고친 것이 다음 main 배포에 운영으로 흘러가지 않게 하기 위해서다.
- Caddyfile 을 고칠 땐 올리기 전에 문법을 확인한다:
  `docker run --rm -v "$PWD/deploy/prod/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile`

## DB 백업과 복원

`.github/workflows/db-backup.yml` 이 매일 03:30 KST 에 운영 postgres 를 `pg_dump -Fc` 로 떠서
S3 `greengorae-db-backups` 에 올린다(판 문서 D1 · C4). 버킷·역할은 greengorae-infra `envs/prod/backup.tf`.
덤프는 30일 보관하고, 덮어쓰거나 지운 이전 버전은 7일 남는다.
GHA 역할은 **올리기만** 한다 — 받기·목록은 사람(파이 `pi-aws-cli`)이 한다.

| | 어떻게 |
|---|---|
| 어디서 받나 | `aws s3 ls s3://greengorae-db-backups/tempio/YYYY/MM/DD/` → `aws s3 cp s3://greengorae-db-backups/tempio/…/tempio-<UTC시각>-<sha>.dump .` |
| 받은 게 맞나 | `aws s3api head-object --bucket greengorae-db-backups --key <키>` 의 `Metadata.sha256` 과 `sha256sum <파일>` 대조 |
| 어디에 복원해 시험하나 | **파이 로컬 일회용 postgres 17 컨테이너.** 개발 서버에 운영 데이터를 넣지 않는다(개인정보 · 개발은 신뢰하지 않는 서버). 포트는 호스트에 열지 않는다 |
| 시험 복원 | `docker run -d --name tempio-restore-test -e NO_TS_TUNE=true -e POSTGRES_USER=tempio -e POSTGRES_PASSWORD=x -e POSTGRES_DB=tempio -v "$PWD:/w:ro" timescale/timescaledb:2.32.1-pg17` → `docker exec tempio-restore-test psql -U tempio -d tempio -c 'SELECT timescaledb_pre_restore()'` → `docker exec tempio-restore-test pg_restore -U tempio -d tempio --no-owner --no-privileges --exit-on-error /w/<파일>.dump` → `docker exec tempio-restore-test psql -U tempio -d tempio -c 'SELECT timescaledb_post_restore()'` → 행 수 확인 → `docker rm -f tempio-restore-test` 와 덤프 파일 삭제 |
| 운영에 되살리기 | 사고 때만. 서버(`server`)를 멈춰 쓰기를 끊고, 지금 DB 를 먼저 한 번 더 덤프해 둔 뒤 `docker exec tempio-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT timescaledb_pre_restore()"'` → `docker exec -i tempio-postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --exit-on-error' < <파일>.dump` → `docker exec tempio-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT timescaledb_post_restore()"'` → `server` 를 다시 띄운다 |

- 2026-10-05 시험: 덤프 7.2MB(DB 73MB) · 테이블 21개 · 21개 전부 행 수가 운영과 같았다(`sensor_readings` 150,745 등).
- 덤프에는 개인정보(회원·토큰)가 들어 있다. 받은 파일은 시험이 끝나면 지운다.
- `sensor_readings` 가 hypertable 이라 복원은 TimescaleDB 이미지에서 `timescaledb_pre_restore()` · `timescaledb_post_restore()` 사이에 한다. 덤프를 뜬 계정(`tempio`)이 복원하는 쪽에도 있어야 한다 — 없으면 압축 정책 작업이 빠진다.
- 2026-12-01 시험(파이): 압축 청크 23개가 든 덤프 2.4MB 를 위 절차로 복원 → `--exit-on-error` 로 0 종료, 행 · 청크 · 압축 정책 · 표 21개 · 마이그레이션 판이 원본과 같았다. 절차 없이 복원하면 오류 5개(`ONLY option not supported on hypertable operations` 등), 계정이 없으면 압축 정책이 빠졌다.
