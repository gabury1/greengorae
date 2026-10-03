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
