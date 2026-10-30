"""clock 주입 규약 래칫 (P1-b).

`app/common/clock.py` 의 규약 §2·§3 을 AST 로 지킨다. 규약이 산문으로만 있으면
다음 엔티티 전환(#5 RefreshToken · #6 Member/Membership · #7 Store)이 각자 다른
철자를 들여올 수 있다 — 파일럿에서 실제로 그랬다(`get_mobile_home_usecase`
혼자 인라인 lambda 였다).

**사정거리를 먼저 읽어라 — 세 구별을 함께 적는다(규약 §3 의 세 줄):**
  · "위반 0" 과 "검사기가 안 봄" 은 다르다.
  · "운영 경로" 와 "코드는 있으나 안 불린다(dead)" 는 다르다.
  · "검사기가 못 보는 형식"(셸 · SQL 파일 · 마이그레이션)은 별도 범주다.

재는 것:
  1. `app/core/application/` 아래 `__init__` 의 `clock` 기본값 == `utc_now`.
     별도 프로세스의 usecase(`app/entrypoints/<워커>/*_usecase.py`)도 1 · 4 · 5 에서
     application 과 같이 잰다(`_iter_usecase_files`).
  2. `clock` 파라미터가 domain · ports · adapters 에 생기지 않는다
     (supabase verifier 1파일 제외 — JWT `exp` 용 unix epoch 초라 타입부터 다르다).
  3. `app/core/ports/` 아래 `clock` 이름을 단 포트 파일이 생기지 않는다.
  4. 속성 철자 — 새 파일은 `self.clock`. `self._clock` 은 device 파일 동결
     인벤토리 안에서만 허용하고, 한 파일이 두 철자를 섞는 것은 금지.
  5. domain · ports · application 의 **벽시계 직접 읽기 동결 인벤토리**.
     늘어나면 실패한다(주입을 안 쓰고 `datetime.now()` 를 부르는 자리).
  6. **타임스탬프 쓰기 경로 인벤토리 + 범주** (`_TIMESTAMP_WRITERS`). 대상 테이블은
     그 dict 의 **키**다 — 여기 이름도 개수도 적지 않는다(늘어난다. 2026-08-01 에
     `control_policies` 가 들어왔다). 규약 §5·§6 이 "무엇이 어디서 쓰이나"를 산문으로 세지
     않고 여기를 가리킨다 — 산문에 쓴 개수는 조용히 썩고, CI 에 있는 목록은 못 썩는다.
     검출은 AST(`app/`) **와** 텍스트(`scripts/**` · `migrations/**`) 둘 다다.
     셸 SQL 은 AST 로 원리적으로 안 보이고, 실제로 그 범주에서 반증이 나왔다
     (`scripts/seed-live.sh` — 라이브 DB 에 `created_at` 없이 members 를 넣는다).
     AST 쪽이 보는 idiom 은 `_scan_python_timestamp_writers` 의 docstring 에 있다.
  7. `dead` 로 분류한 쓰기가 **여전히 dead 인지**(호출자 0건). 범주가 산문이면
     그것도 썩는다 — 누가 배선하면 여기가 빨개져 재분류를 강제한다.

**못 보는 파이썬 idiom** — 비-Python 범주와 같은 급으로 적는다. 이것들은 `app/` 안에
있고 문법도 Python 인데 6번 검출기가 원리적으로 못 본다:
  · `update(orm.MemberRow)` 처럼 **Attribute 로 한정한 row 클래스**. 검출기는 Name
    (`MemberRow`) · `MemberRow.__table__` · 지역 별칭만 푼다.
  · `row.updated_at = now` — 잠근 엔티티를 고쳐 flush 로 나가는 dirty UPDATE.
    쓰기 구문 자체가 없어 AST 에 걸릴 노드가 없다.
  · `session.add(entity)` 처럼 **변수를 거친** ORM 삽입(생성자를 그 자리에 인라인한
    `session.add(MemberRow(...))` 는 본다). 변수를 따라가려면 dataflow 가 필요하다.
이 idiom 들로 `_TIMESTAMP_WRITERS` 대상 테이블의 타임스탬프를 쓰면 6번은 **조용히
통과한다.** 그런
코드를 넣는 사람이 `_TIMESTAMP_WRITERS` 를 손으로 갱신해야 한다 — 여기서 "위반이
없다"고 읽지 마라(규약 §3 의 첫 번째 구별: "위반 0" 과 "검사기가 안 봄" 은 다르다).

안 재는 것: adapters · common 의 벽시계 직접 읽기(경로가 넓고 정당한 자리가 섞여
있다 — 규약 §3 의 사정거리 문단), "execute 당 한 번만 읽는다"(가장 큰 기존 소비자
`social_login_usecase` 가 이미 두 번 읽는다), 그리고 "어느 컬럼을 DB 시계로
남기나"(규약 §4·§6 의 **판정**) — 그건 각 쓰기 문장 옆 주석과 포트 docstring 이
진다. 6번이 굳히는 것은 판정이 아니라 **판정의 입력**(쓰기 경로 목록과 범주)이다.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = REPO_ROOT / "app"
APPLICATION_ROOT = APP_ROOT / "core" / "application"
DOMAIN_ROOT = APP_ROOT / "core" / "domain"
PORTS_ROOT = APP_ROOT / "core" / "ports"
ADAPTERS_ROOT = APP_ROOT / "core" / "adapters"
ENTRYPOINTS_ROOT = APP_ROOT / "entrypoints"

# JWT `exp`(unix epoch 초) 검증용이라 앱 도메인 시각이 아니다 — 규약 §3 의 유일한
# 생성자 주입 예외. 파일 단위로 뺀다.
_CLOCK_PARAM_EXEMPT_FILES = frozenset({"supabase_dashboard_token_verifier.py"})

# `self._clock` 을 쓰는 파일 동결 인벤토리. **2026-08-05 에 비었다** — 남아 있던
# 다섯이 전부 device 유즈케이스였고, 그 갈래를 쓸면서 정본 철자(`self.clock`, 규약 §2)로
# 옮겼다. 동결 사유였던 "그 파일 안의 철자가 오히려 갈린다" 는 재보니 레포에서 이미
# 깨져 있었다 — `ops/complete_work_order_usecase` 와
# `membership/revoke_store_invitation_usecase` 가 `self.clock` 에 `self._의존` 을 섞어
# 쓰고 이 래칫이 통과시킨다. 갈리는 것은 `clock` 이 아니라 의존 이름 규약 쪽이었다.
#
# NOTE 이 집합이 비어도 테스트는 산다 — 새로 생기는 자리를 잡는 것이 목적이다.
_UNDERSCORE_CLOCK_FILES = frozenset()

# core 안에서 주입받은 clock 이 아니라 **벽시계를 직접** 읽는 자리 (실측 2026-08-01).
# 규약 §3 이 금지하는 모양이지만 이미 있는 잔여다 — 줄이는 건 각 엔티티 항목의 몫이고,
# 이 래칫은 **늘지 않는 것**만 보장한다. 값은 한 파일 안의 읽기 횟수.
_WALL_CLOCK_READS = {
    # 노드 자동등록 실패 로그의 시각 — 리포트 처리 경로가 usecase 를 안 거친다.
    "app/core/domain/services/device/report_service.py": 1,
    # `send_command` — 명령 payload 에 박히는 발행 시각. MQTT 경로라 usecase 를 안 거친다
    # (§2 의 주입점이 없는 자리다).
    "app/core/domain/services/device/command_service.py": 1,
    # `process_ack` — ACK 수신 시각. 원자 `settle(*, …, now)` 가 `acked_at` 을 DB 시계
    # (`func.now()`)에서 앱 시계로 옮기면서 생겼다. 시계를 어댑터가 읽으면 §3 위반이므로
    # 여기서 읽어 내린다. 옛 구독기 콜백은 usecase 를 안 거치고, 저장 워커 usecase 는
    # 거치지만 두 길이 본문 하나를 쓰도록 시계도 여기서 읽는다.
    # 판정 (a)(b)(c) 는 `ports/repositories/telemetry_repository.settle` docstring.
    "app/core/domain/services/device/command_ack_service.py": 1,
    # 수신 시각을 서버 UTC 로 확정한다(노드 시계 불신) — 포트 계약 안의 기본값.
    "app/core/ports/contracts/sensor_report.py": 1,
    # 여기 있던 셋(`create_store_invitation_usecase` ·
    # `get_store_schedule_usecase` · `save_store_schedule_usecase`)은 2026-08-01 에
    # 전부 걷혔다 — Store 전환이 스케줄 둘을, Member/Membership 전환이 초대 하나를
    # 각각 생성자 `clock` 키워드 기본값으로 올렸다. 두 갈래가 병렬로 걷어서 합칠 때
    # 양쪽 목록이 서로를 남기고 있었다(둘 다 자기가 안 걷은 쪽만 적었다).
    # NOTE 이 dict 가 비어도 테스트는 산다 — 새로 생기는 자리를 잡는 것이 목적이다.
}

# ─────────────────────────────────────────────────────────────────────────────
# 쓰기 경로 인벤토리 — 규약 §5·§6 의 "정본 목록"
# ─────────────────────────────────────────────────────────────────────────────
# 대상 테이블(= 아래 dict 의 키)의 `created_at`/`updated_at` 에 닿는 쓰기와 그 범주다.
# 값을 명시로 주든 `server_default now()` 에 맡기든 둘 다 "닿는" 것으로 센다 —
# 두 시계가 섞이는지를 재는 목록이라 후자가 오히려 핵심이다.
#
# NOTE **"모든 쓰기" 라고 읽지 마라 — 이 파일 안에 검사되지 않는 전칭 주장을 두지 않는다.**
# 아래 테스트가 강제하는 것은 한 방향뿐이다: *여기 적힌 줄은 검출기가 실제로 다시 잰다,
# 그리고 검출기가 잰 것 중 여기 없는 줄은 없다.* 검출기 **사정거리 밖**의 쓰기는
# 원리적으로 이 등식에 안 들어온다(모듈 docstring 의 "못 보는 파이썬 idiom" 세 가지).
# 그런 줄이 이 목록에 들어와 있다면 근거는 검사기가 아니라 **그때 사람이 돌린 grep 한
# 번**이고, 그 보증은 다음 커밋에 만료된다. 사정거리 밖을 세려면 grep 을 다시 돌려라.
#
# 어떤 테이블이 여기 있나: 규약 §6 이 "이미 앱 시계"로 판정한 자리다. 그 판정의 (c)
# ("같은 컬럼을 다른 쓰기 경로가 계속 DB 시계로 찍지 않는다")를 재려면 그 테이블의 쓰기
# 목록이 정확해야 한다. §6 이 "DB 시계 유지"로 판정한 컬럼은 쓰기가 몇이든 판정이 안
# 바뀌므로 여기 없다.
#
# NOTE **테이블 칸을 통째로 지우면 이 래칫은 조용히 통과한다.** 검출기는 이 dict 의 키만
# 훑기 때문에(`_scan_*` 의 `found = {table: {} for table in _TIMESTAMP_WRITERS}`), 키가
# 사라지면 그 테이블의 쓰기도 함께 안 보이게 된다. 2026-08-01 에 뮤테이션으로 실측했다 —
# 줄 하나를 빼면 넷 다 빨개지는데(운영 둘 · dev 하나 · 비-Python 하나), **키를 빼면
# 초록**이다. 즉 이 등록부는 "목록이 조용히 줄어드는 것"은 잡지만 "판정 대상에서
# 통째로 빠지는 것"은 못 잡는다. 후자를 막는 것은 §6 표와 이 주석뿐이다 — 어느 컬럼을
# 앱 시계로 옮겼다면 그 테이블 키를 지우지 마라.
#
# NOTE **개수를 세지 마라 — 목록은 늘어난다.** 2026-08-01 항목 7(Store 정본화)이
# `control_policies` 를, 같은 날 배치표 §8(Telemetry)이 `sensor_readings` 를 들여왔다.
# 그 전 판본의 이 주석은 "쓰기 목록이 정확해야 하는 **유일한 두 테이블**" 이라고 적었고,
# 그 전칭이 한 판 만에 거짓이 됐다. 그 뒤 판본은 "세 번째" 라는 서수를 적었는데,
# 그 서수를 쓴 커밋에서 이미 키가 넷이었다 — 역시 **합류 전에, 쓰인 순간 거짓**이었다. 지금 몇
# 테이블인지 알고 싶으면 `_TIMESTAMP_WRITERS` 의 키를 읽어라 — 여기 숫자도 서수도 쓰지
# 않는다.
#
# **이 목록이 정본이다 — 규약 산문은 개수를 세지 않고 여기를 가리킨다.**
# 목록이 달라지면 이 테스트가 빨개지고, 여기 한 줄을 고치는 행위가 "확인했다"는
# 서명이 된다(`tests/unit/test_orm_conventions.py` 의 `_EXPECTED_FIND_BY_DEFS` 와 같은 모양).
#
# 범주가 값의 절반이다. 세 라운드가 전부 "몇 경로냐"에서 깨졌는데, 매번 원인은 개수가
# 아니라 **범주를 안 적은 것**이었다:
#   운영        호출자가 실재하고 프로덕션에서 도달한다
#   dev 전용    dev 시드. 규약의 제외 대상이지만 죽은 코드는 아니다(§5)
#   비-Python   AST 로 원리적으로 안 보인다. 이 범주가 3차 반증을 냈다
#   dead        코드는 있으나 호출자 0건. `test_dead_timestamp_writers_are_still_dead`
#               가 그 사실 자체를 잰다 — 배선되면 빨개진다
_TIMESTAMP_WRITERS: dict[str, dict[str, str]] = {
    "members": {
        # 2026-08-01 Member/Membership 전환: 채널로 갈렸던 두 어댑터
        # (`PostgresMemberRepository` = 모바일 · `PostgresAdminMemberRepository` = 대시보드)가
        # 엔티티 기준 하나로 합쳐졌다. 쓰기 자리도 원자 `claim`(신규 INSERT)과 정본
        # `update`(통짜 UPDATE) 둘로 줄었다. `_persist` 는 `update` 에 흡수됐고,
        # 호출자 0건이던 `_insert`(`dead`)는 파일과 함께 사라졌다 — 그래서 오늘
        # `dead` 범주의 점유자가 0이다(`test_dead_timestamp_writers_are_still_dead` 는
        # 그 상태에서도 돌지만 재는 대상이 없다는 뜻이다. "위반 0"이 아니라 "대상 0").
        "app/core/adapters/outbound/persistence/repositories/postgres_member_repository.py"
        "::PostgresMemberRepository.claim": "운영",
        "app/core/adapters/outbound/persistence/repositories/postgres_member_repository.py"
        "::PostgresMemberRepository.update": "운영",
        "app/core/adapters/outbound/persistence/dev_seed.py::ensure_dev_membership_context": "dev 전용",
        # NOTE dev 시드가 아니다. 헤더가 "대시보드 live 테스트용 seed" 이고
        # `sudo docker exec -i tempio-postgres psql` 로 **라이브 DB** 에 붙어 플랫폼
        # admin 행을 `created_at` 없이 INSERT 한다 → `server_default now()`(DB 시계).
        # 즉 운영 DB 에 DB 시계로 찍힌 members 행이 실재하고,
        # `postgres_member_queries.list_members` 의 정렬이 거기서 두 시계를 섞는다.
        "scripts/seed-live.sh": "비-Python",
        # NOTE **타임스탬프를 안 쓴다.** 검출기가 `members` 를 UPDATE 한다는 이유로 잡은
        # 자리다. `phone` 표기만 값객체 표기로 접고 `updated_at` 은 일부러 안 건드린다 —
        # 같은 번호를 다르게 적어 둔 것을 고친 것이라 "이 회원이 수정됐다"가 아니다.
        # 움직이면 "언제 바뀐 회원인가"가 흐려진다(엔티티가 무변경을 no-op 으로 두는 근거와 같다).
        "migrations/versions/20260804_0001_normalize_member_phones.py": "마이그레이션",
    },
    "aircons": {
        "app/core/adapters/outbound/persistence/repositories/postgres_aircon_repository.py"
        "::PostgresAirconRepository.create": "운영",
        "app/core/adapters/outbound/persistence/repositories/postgres_aircon_repository.py"
        "::PostgresAirconRepository.update": "운영",
        "app/core/adapters/outbound/persistence/dev_seed.py::ensure_dev_mobile_test_data": "dev 전용",
        # NOTE **타임스탬프를 안 쓴다.** 검출기가 `update aircons` 를 보고 잡은 자리다.
        # 없던 `zone_id` 칸이 생겨 채워진 것이지 그 에어컨이 바뀐 것이 아니라 `updated_at`
        # 을 일부러 안 건드린다 — 움직이면 "언제 바뀐 에어컨인가"가 흐려진다
        # (`20260804_0001` 이 `members` 에서 같은 근거로 같은 선택을 했다).
        "migrations/versions/20260814_0001_add_zones.py": "비-Python",
        # NOTE **타임스탬프를 안 쓴다.** 검출기가 `update(aircons)` 를 보고 잡은 자리다 —
        # 존 삭제가 배정을 풀면서 `zone_id` 만 쓰고 `updated_at` 은 일부러 안 건드린다.
        # 근거는 그 슬롯 주석에 있고 요지는 규약 §4 (c)다: 이 경로에는 앱 시계를 내려보낼
        # 인자가 없어 `func.now()` 밖에 못 쓰는데, 같은 컬럼을
        # `PostgresAirconRepository.update` 가 엔티티 값(앱 시계)으로 쓰므로 찍는 순간
        # **한 컬럼이 두 시계로 갈린다**. 바로 위 마이그레이션이 같은 칸을 채우면서 같은
        # 선택을 했다.
        # 범주가 `dead` 가 아닌 이유: 창구가 그 슬롯을 직접 부른다(`DeleteZoneUsecase`).
        # `dead` 로 적으면 `test_dead_timestamp_writers_are_still_dead` 가 그 호출을 보고
        # 빨개진다.
        #
        # NOTE **존 배정은 이제 이 목록에 자리가 없다.** 전량 교체 슬롯
        # (`PostgresZoneRepository.replace_aircons`, 2026-08-17 철거)이 여기 한 줄을 갖고
        # 있었는데, 배정이 `PostgresAirconRepository.update`(바로 위 "운영" 줄)로 옮겨졌다 —
        # 새 쓰기 경로가 생긴 것이 아니라 이미 등록된 경로를 타게 된 것이다. 그 통짜 UPDATE
        # 는 `updated_at` 에 엔티티 값을 쓰고, 배정 전이(`Aircon.enter_zone`/`leave_zone`)가
        # 그 값을 안 움직이므로 읽은 값이 그대로 되쓰인다 — 시계가 갈리지 않는다.
        "app/core/adapters/outbound/persistence/repositories/postgres_zone_repository.py"
        "::PostgresZoneRepository.delete": "운영",
    },
    # 2026-08-01 #5(RefreshToken) 전환이 들여왔다.
    # 여기 들어온 이유는 위 두 테이블과 같다 — 규약 §4 (c)("같은 컬럼을 다른 쓰기
    # 경로가 계속 DB 시계로 찍지 않는다")를 재려면 쓰기 목록이 정확해야 하는 테이블만
    # 여기 있다. `refresh_tokens` 의 `created_at`·`revoked_at` 은 아래 넷이 전부
    # 앱 시계로 쓴다. 하나라도 `func.now()` 로 되돌리면 한 컬럼이 두 시계로 갈린다.
    #
    # NOTE `revoked_at` 이 (c) 를 강제하는 실물 사례다. U 슬롯(`update`)은 통짜 UPDATE 라
    # `mutate` 가 엔티티에 박은 값(= usecase 의 `self.clock()`)을 쓸 수밖에 없는데,
    # 구 코드의 선행 폐기 두 문장은 `func.now()` 였다 — 그대로 뒀으면 한 컬럼이 두
    # 시계로 갈렸을 자리다.
    #
    # NOTE **2026-08-02 로 목록이 줄었다 — 쓰기가 사라진 것이지 검사가 빠진 게 아니다.**
    # 원자 `issue`/`rotate` 와 그 둘이 공유하던 `_insert_refresh_token` 이 정본 슬롯
    # (`create` · `update`)으로 접혔다. 두 원자가 갖고 있던 `.values(revoked_at=…)` 는
    # 엔티티 전이(`RefreshToken.revoke` / `.revoke_for_rotation`)로 올라가 U 슬롯의
    # 통짜 UPDATE 를 타므로, `revoked_at` 을 SQL 로 직접 찍는 자리는 이제 없다.
    "refresh_tokens": {
        # `created_at`·`revoked_at` 을 엔티티 값(앱 시계)으로 넣는 INSERT.
        # 컬럼 드리프트는 `test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` 가 잰다.
        "app/core/adapters/outbound/persistence/repositories/postgres_refresh_token_repository.py"
        "::PostgresRefreshTokenRepository.create": "운영",
        "app/core/adapters/outbound/persistence/repositories/postgres_refresh_token_repository.py"
        "::PostgresRefreshTokenRepository.update": "운영",
    },
    # 2026-08-01 항목 7(Store 정본화)이 들여왔다. 구
    # `postgres_store_repository.update_store_temperature_range` 는 `updated_at=func.now()`
    # (DB 시계)였는데, 04 §7 배치표가 `retune(..., now)` 를 요구해 **운영 쓰기가 앱
    # 시계로 옮겨졌다.** 그래서 `control_policies.updated_at` 이 §6 의 "이미 앱 시계"
    # 칸으로 들어왔고, (c)를 재려면 이 목록이 필요해졌다.
    "control_policies": {
        "app/core/adapters/outbound/persistence/repositories/postgres_control_policy_repository.py"
        "::PostgresControlPolicyRepository.retune": "운영",
        # `updated_at` 을 안 준다 → `server_default now()`(DB 시계). 신규 매장의 기본
        # 정책이라 `retune` 이 덮어쓰기 전까지는 DB 시계 값이 산다 — 두 시계가 한 컬럼에
        # 섞이는 지점이 여기다. 감수 근거는 §6 판정 (b)·(c)(읽는 코드 0건)에 있다.
        "app/core/adapters/outbound/persistence/repositories/postgres_store_repository.py"
        "::PostgresStoreRepository._insert_default_control_policy": "운영",
        # upsert 의 `set_` 이 `"updated_at": func.now()` 다 — dev 시드라 판정에서 뺀다.
        "app/core/adapters/outbound/persistence/dev_seed.py::ensure_dev_mobile_test_data": "dev 전용",
        # Alembic `op.execute("insert into control_policies …")` 원문 SQL. AST 가 보는
        # 것은 `text(...)` 리터럴뿐이라 이 형식은 원리적으로 안 보인다 —
        # `_scan_non_python_timestamp_writers` 의 텍스트 스캔이 잡는다. `updated_at` 을
        # 안 줘서 역시 DB 시계이며, 기존 매장 전부에 한 번 찍혔다.
        "migrations/versions/20260710_0001_backfill_store_default_control_policies.py": "비-Python",
    },
    # 2026-08-01 배치표 §8(TelemetryRepository 정본 C)이 들여왔다. 구
    # `save_sensor_reading` 은 `.values()` 에 `created_at` 을 안 넣어 `server_default now()`
    # (DB 시계)를 받았는데, 정본 `create(reading)` 이 엔티티의 `created_at`(앱 시계)을
    # 명시로 쓴다 — 즉 이 컬럼도 "이미 앱 시계" 칸으로 옮겨졌고, 그러면 §4 (c) 를 재기 위해
    # 쓰기 목록이 필요해진다. 합류 검수 전까지 이 키가 없어서, `sensor_readings` 로 가는
    # 새 쓰기는 이 래칫에 조용히 안 걸렸다(같은 편집이 `members` 에서는 빨개졌다).
    #
    # NOTE (c) 는 **운영 범주 안에서만 통과**한다 — `members` 와 같은 모양이다. dev 시드와
    # `scripts/seed-live.sh`(라이브 DB 에 psql 로 붙는다)가 `created_at` 을 안 줘 DB 시계로
    # 찍는다. 감수 근거는 판정 (b) 다 — `created_at` 이 정렬 키도 커서도 아니라는 것.
    # 그 판정의 근거와 세는 명령은 포트 `telemetry_repository.create` docstring 에 있다.
    "sensor_readings": {
        "app/core/adapters/outbound/persistence/repositories/postgres_telemetry_repository.py"
        "::PostgresTelemetryRepository.create": "운영",
        # 저장 워커의 묶음 넣기(`ReportService.process_reports`). 칸마다 `create` 와 같은 값을
        # 적는다(엔티티의 `created_at`).
        "app/core/adapters/outbound/persistence/repositories/postgres_telemetry_repository.py"
        "::PostgresTelemetryRepository.create_many": "운영",
        "app/core/adapters/outbound/persistence/dev_seed.py::ensure_dev_mobile_test_data": "dev 전용",
        "scripts/seed-live.sh": "비-Python",
        # NOTE **타임스탬프를 안 쓴다.** 검출기가 `update sensor_readings` 를 보고 잡은
        # 자리다. 없던 `zone_id` 칸이 생겨 오늘의 매핑으로 채워진 것이지 그 리딩이 바뀐 것이
        # 아니라 `created_at` 을 일부러 안 건드린다 — `aircons` 줄의 `20260814_0001` 과 같은
        # 선택이다.
        "migrations/versions/20261002_0001_sensor_reading_zone.py": "비-Python",
        # NOTE **타임스탬프를 안 쓴다.** 검출기가 `update(sensor_readings)` 를 보고 잡은
        # 자리다 — 존 삭제가 리딩의 귀속을 풀면서 `zone_id` 만 쓰고 `created_at` 은 일부러 안
        # 건드린다. 이 경로에는 앱 시계를 내려보낼 인자가 없어 `func.now()` 밖에 못 쓰는데,
        # 같은 컬럼을 `PostgresTelemetryRepository.create` 가 엔티티 값(앱 시계)으로 쓰므로
        # 찍는 순간 한 컬럼이 두 시계로 갈린다(`aircons` 줄의 같은 슬롯과 같은 근거).
        # 범주가 `dead` 가 아닌 이유도 같다 — 창구가 그 슬롯을 직접 부른다(`DeleteZoneUsecase`).
        "app/core/adapters/outbound/persistence/repositories/postgres_zone_repository.py"
        "::PostgresZoneRepository.delete": "운영",
    },
    # 2026-08-02 StoreInvitation 정본화가 들여왔다. 구 `revoke` 와 구 `issue` 안의
    # `_revoke_open_for_reissue` 는 각각 `.values(revoked_at=func.now())` 를 발행했고,
    # 구 `redeem` 은 `.values(used_at=func.now())` 였다 — **한 컬럼에 쓰기 경로가 둘**이라
    # 규약 §6 판정 (c) 가 앱 시계로의 이동을 막고 있던 자리다.
    #
    # 그 셋이 정본 U(`update`) 하나로 합쳐지면서 (c) 가 성립한다: 통짜 UPDATE 라
    # `revoked_at`·`used_at` 에 **엔티티가 정한 값**(= usecase 의 `self.clock()`)을 쓸 수밖에
    # 없고, 같은 컬럼을 DB 시계로 찍는 다른 경로가 이제 없다. 그래서 이 테이블 키가 여기
    # 들어왔다 — (c) 를 재려면 쓰기 목록이 정확해야 한다.
    #
    # NOTE **`created_at` 은 여전히 DB 시계다**(§6 표에 그대로 남는다). 30초 재발급 쿨다운이
    # `created_at > now() - 30s` 로 DB 시계끼리 비교하기 때문이고, 아래 두 쓰기는 그 컬럼을
    # `.values()` 에 **안 적는다** — 한 테이블 안에서 컬럼마다 시계가 갈리는 자리다.
    # 그 비대칭을 재는 것은 이 등록부가 아니라 `test_orm_conventions.py` 의
    # `_CANON_CRUD_ADAPTERS` 여섯째 칸(`create` 의 db_owned = {"created_at"})이다.
    "store_invitations": {
        "app/core/adapters/outbound/persistence/repositories/postgres_store_invitation_repository.py"
        "::PostgresStoreInvitationRepository.create": "운영",
        "app/core/adapters/outbound/persistence/repositories/postgres_store_invitation_repository.py"
        "::PostgresStoreInvitationRepository.update": "운영",
        # Alembic `op.execute("… update store_invitations set revoked_at = now() …")` 원문 SQL.
        # 부분 UNIQUE 를 걸기 전에 (매장, 역할)당 열린 초대를 하나만 남기고 나머지를 폐기한
        # **일회성 백필**이다 — 그때 DB 시계로 찍힌 `revoked_at` 이 실 DB 에 남아 있다.
        # (c) 판정을 이것 때문에 뒤집지 않는 이유: 이 경로는 다시 실행되지 않는다(마이그레이션
        # 은 한 번 적용되고 그 뒤로 이 컬럼에 쓰지 않는다). 그래도 **"없다"고 적지 않는다** —
        # 옛 행의 `revoked_at` 이 앱 시계가 아니라는 사실은 남는다.
        "migrations/versions/20260708_0001_store_invitation_open_unique.py": "비-Python",
    },
}

# ORM 클래스 → 테이블. 어댑터는 `AirconRow`/`AirconRow.__table__`/지역 별칭
# (`aircons = AirconRow.__table__`) 세 형태를 섞어 쓴다 — 셋 다 잡는다.
_ROW_CLASS_TO_TABLE = {
    "MemberRow": "members",
    "AirconRow": "aircons",
    "RefreshTokenRow": "refresh_tokens",
    "ControlPolicyRow": "control_policies",
    "SensorReadingRow": "sensor_readings",
    "StoreInvitationRow": "store_invitations",
}
# SQLAlchemy Core 쓰기 진입 **함수**(Name 호출) — `insert(t)` · `update(t)` 형태.
# DELETE 는 타임스탬프에 안 닿으므로 뺀다.
# (ORM 쪽 `session.add(Row(...))` 는 `_session_add_table` 이 따로 본다.)
_WRITE_VERBS = frozenset({"insert", "pg_insert", "update"})
# 같은 쓰기의 **메서드 철자** — `t.insert().values(...)` · `t.update().where(...)`.
# 2026-08-01 항목 7 전까지는 Name 호출만 봤는데, 그 판이 넣은
# `postgres_store_repository._insert_default_control_policy` 가 이 철자라
# 검출기 사정거리 **밖**이었다. 수신자가 테이블로 풀릴 때만 센다 —
# `select(...)`/`stmt.` 같은 다른 수신자는 `_table_of` 가 None 을 줘서 안 걸린다.
_WRITE_METHODS = frozenset({"insert", "update"})
# AST 가 못 보는 **형식**. 셸 히어독 SQL · Alembic 의 `op.execute("...")` 원문.
# (`app/` 안에 인라인된 `text("...")` 원문 SQL 은 `_raw_sql_tables` 가 AST 로 본다.)
_NON_PYTHON_ROOTS = ("scripts", "migrations")
_RAW_SQL_WRITE = re.compile(
    r"(?:insert\s+into|update)\s+"
    r"(members|aircons|refresh_tokens|control_policies|sensor_readings|store_invitations)\b",
    re.IGNORECASE,
)


def _iter_py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _iter_usecase_files() -> list[Path]:
    """application 전부 + 별도 프로세스 진입점 패키지에 사는 usecase(`entrypoints/<워커>/*_usecase.py`)."""
    return _iter_py_files(APPLICATION_ROOT) + sorted(ENTRYPOINTS_ROOT.glob("*/*_usecase.py"))


def _rel(path: Path) -> str:
    return str(path.relative_to(APP_ROOT.parent))


def _clock_params(tree: ast.Module) -> list[tuple[str, ast.arg, ast.expr | None]]:
    """`__init__` 의 `clock` 파라미터를 (클래스명, arg, 기본값) 으로 모은다."""
    found: list[tuple[str, ast.arg, ast.expr | None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for item in node.body:
            if not isinstance(item, ast.FunctionDef) or item.name != "__init__":
                continue
            args = item.args
            positional = args.posonlyargs + args.args
            # 기본값은 뒤에서부터 붙는다 — 길이를 맞춰 앞을 None 으로 채운다.
            positional_defaults: list[ast.expr | None] = [
                *([None] * (len(positional) - len(args.defaults))),
                *args.defaults,
            ]
            for arg, default in zip(positional, positional_defaults, strict=True):
                if arg.arg == "clock":
                    found.append((node.name, arg, default))
            for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
                if arg.arg == "clock":
                    found.append((node.name, arg, default))
    return found


def _self_clock_spellings(tree: ast.Module) -> set[str]:
    """그 파일이 쓰는 `self.clock` / `self._clock` 철자 집합."""
    spellings: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and node.attr in ("clock", "_clock")
        ):
            spellings.add(node.attr)
    return spellings


def _is_wall_clock_call(node: ast.AST) -> bool:
    """`datetime.now(...)` · `utc_now()` · `time.time()` 호출인가."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "utc_now"
    if isinstance(func, ast.Attribute):
        if func.attr == "now" and isinstance(func.value, ast.Name) and func.value.id == "datetime":
            return True
        if func.attr == "time" and isinstance(func.value, ast.Name) and func.value.id == "time":
            return True
    return False


def _table_of(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """`insert(...)` 의 첫 인자가 가리키는 테이블 이름(모르면 None)."""
    if isinstance(node, ast.Name):
        return _ROW_CLASS_TO_TABLE.get(node.id) or aliases.get(node.id)
    if isinstance(node, ast.Attribute) and node.attr == "__table__" and isinstance(node.value, ast.Name):
        return _ROW_CLASS_TO_TABLE.get(node.value.id)
    return None


def _table_aliases(tree: ast.Module) -> dict[str, str]:
    """`aircons = AirconRow.__table__` 같은 지역 별칭을 모은다(모듈 전체 스캔)."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target, value = node.targets[0], node.value
        if not isinstance(target, ast.Name):
            continue
        if (
            isinstance(value, ast.Attribute)
            and value.attr == "__table__"
            and isinstance(value.value, ast.Name)
        ):
            table = _ROW_CLASS_TO_TABLE.get(value.value.id)
            if table is not None:
                aliases[target.id] = table
    return aliases


def _session_add_table(node: ast.Call) -> str | None:
    """`session.add(MemberRow(...))` 의 테이블 이름(아니면 None).

    생성자를 그 자리에 인라인한 형태만 본다. `entity = MemberRow(...)` 후
    `session.add(entity)` 는 dataflow 가 필요해 못 본다(모듈 docstring 의
    "못 보는 파이썬 idiom").
    """
    if not (isinstance(node.func, ast.Attribute) and node.func.attr == "add" and node.args):
        return None
    inner = node.args[0]
    if not (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)):
        return None
    return _ROW_CLASS_TO_TABLE.get(inner.func.id)


def _raw_sql_tables(node: ast.Call) -> set[str]:
    """`text("update members set ...")` 안의 원문 SQL 이 건드리는 테이블.

    `app/` 은 텍스트 스캔 대상이 아니라서(스캔은 `scripts/**`·`migrations/**` 뿐)
    코드 안에 인라인된 원문 SQL 은 여기서 본다. 문자열 리터럴만 본다 — f-string ·
    변수로 조립한 SQL 은 못 본다.
    """
    func = node.func
    is_text_call = (isinstance(func, ast.Name) and func.id == "text") or (
        isinstance(func, ast.Attribute) and func.attr == "text"
    )
    if not (is_text_call and node.args):
        return set()
    arg = node.args[0]
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
        return set()
    return {match.group(1).lower() for match in _RAW_SQL_WRITE.finditer(arg.value)}


def _scan_python_timestamp_writers() -> dict[str, dict[str, None]]:
    """`app/` 에서 `_TIMESTAMP_WRITERS` 대상 테이블로 가는 쓰기를 `파일::심볼` 로 모은다.

    보는 idiom 은 넷이다:
      · `insert`/`pg_insert`/`update` **Name 호출** + 첫 인자가 Row 클래스 ·
        `Row.__table__` · 지역 별칭.
      · `t.insert()`/`t.update()` — **메서드 철자**. 수신자가 같은 세 형태로 풀릴 때만.
      · `session.add(Row(...))` — 생성자 인라인 형태.
      · `text("insert into members …")` — 코드 안에 인라인된 원문 SQL 문자열 리터럴.
    못 보는 idiom 은 모듈 docstring 에 따로 적었다(Attribute 한정 row 클래스 ·
    dirty flush · 변수를 거친 `session.add`).
    """
    found: dict[str, dict[str, None]] = {table: {} for table in _TIMESTAMP_WRITERS}
    for path in _iter_py_files(APP_ROOT):
        tree = ast.parse(path.read_text())
        aliases = _table_aliases(tree)

        def visit(
            node: ast.AST, scope: tuple[str, ...], *, aliases: dict[str, str] = aliases, path: Path = path
        ) -> None:
            for child in ast.iter_child_nodes(node):
                child_scope = scope
                if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                    child_scope = (*scope, child.name)
                if isinstance(child, ast.Call):
                    tables: set[str] = set()
                    if isinstance(child.func, ast.Name) and child.func.id in _WRITE_VERBS:
                        table = _table_of(child.args[0], aliases) if child.args else None
                        if table is not None:
                            tables.add(table)
                    if isinstance(child.func, ast.Attribute) and child.func.attr in _WRITE_METHODS:
                        # `t.insert()` / `t.update()` — 수신자가 테이블로 풀릴 때만.
                        table = _table_of(child.func.value, aliases)
                        if table is not None:
                            tables.add(table)
                    added = _session_add_table(child)
                    if added is not None:
                        tables.add(added)
                    tables |= _raw_sql_tables(child)
                    for table in tables:
                        if table in found:
                            found[table][f"{_rel(path)}::{'.'.join(scope)}"] = None
                visit(child, child_scope)

        visit(tree, ())
    return found


def _scan_non_python_timestamp_writers() -> dict[str, dict[str, None]]:
    """셸·마이그레이션의 **원문 SQL** 에서 같은 쓰기를 찾는다 (AST 가 못 보는 형식)."""
    found: dict[str, dict[str, None]] = {table: {} for table in _TIMESTAMP_WRITERS}
    for root_name in _NON_PYTHON_ROOTS:
        root = REPO_ROOT / root_name
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            for match in _RAW_SQL_WRITE.finditer(text):
                table = match.group(1).lower()
                if table in found:
                    found[table][str(path.relative_to(REPO_ROOT))] = None
    return found


def test_timestamp_write_paths_inventory_is_frozen() -> None:
    """타임스탬프 쓰기 경로와 그 **범주**가 동결돼 있다 (규약 §5·§6).

    대상 테이블은 `_TIMESTAMP_WRITERS` 의 키다(§6 이 "이미 앱 시계"로 판정한 자리).

    규약 산문은 "몇 경로다" 를 말하지 않고 이 인벤토리를 가리킨다. 세 라운드가 전부
    산문의 개수·전칭 주장에서 깨졌기 때문이다 — 산문의 개수는 조용히 썩고, 여기 것은
    못 썩는다. 새 쓰기가 생기면 여기가 빨개지고, 한 줄을 추가하며 **범주를 고르는
    행위**가 "이게 운영인지 dev 인지 dead 인지 봤다"는 서명이 된다.

    NOTE 검출을 AST 로만 하지 않는다. `scripts/**`·`migrations/**` 의 원문 SQL 도 센다 —
    `scripts/seed-live.sh` 가 라이브 DB 에 members 를 넣는데 AST 로는 원리적으로 안
    보였고, 그게 3차 반증이었다.

    NOTE 사정거리를 먼저 읽어라. AST 가 보는 idiom 은 `_scan_python_timestamp_writers`
    의 docstring 에, **못 보는** idiom 은 모듈 docstring 에 있다. 사정거리 밖에서
    타임스탬프를 쓰면 이 테스트는 조용히 통과한다 — 그때는 사람이 여기 한 줄을 넣어야
    한다.
    """
    measured = _scan_python_timestamp_writers()
    for table, locations in _scan_non_python_timestamp_writers().items():
        measured[table].update(locations)

    expected = {table: sorted(writers) for table, writers in _TIMESTAMP_WRITERS.items()}
    actual = {table: sorted(locations) for table, locations in measured.items()}
    assert actual == expected, (
        "타임스탬프 쓰기 경로 인벤토리가 달라졌다"
        "(app/common/clock.py §5·§6 이 이 목록을 정본으로 가리킨다).\n"
        f"  기대: {expected}\n"
        f"  실측: {actual}\n"
        "새 쓰기를 넣었다면 `_TIMESTAMP_WRITERS` 에 **범주와 함께** 추가하라"
        "(운영 / dev 전용 / 비-Python / dead). 지웠다면 여기서도 지워라."
    )


def test_dead_timestamp_writers_are_still_dead() -> None:
    """`dead` 로 분류한 쓰기는 호출자가 정말 0건이다 (규약 §3 의 세 번째 구별).

    범주를 산문으로만 적으면 그것도 썩는다. 누가 dead 심볼을 배선하면 여기가 빨개져서,
    규약 문서와 그 포트 docstring 을 함께 고치게 만든다.

    NOTE **범주별 인벤토리를 알고 싶으면 여기서 읽지 말고 등록부에서 세라.** 이 자리에는
    답을 적지 않는다 — 전 판본은 세는 명령과 **그 답까지** 적었고, 그 답은 **쓰인 그 순간
    이미 거짓이었다**(적힌 값 4·2·1·0, 그 커밋에서 같은 명령을 돌린 실제 값 10·3·2·0).
    합류가 깨뜨린 것이 아니라 **명령을 안 돌리고 손으로 센 것**이다. 세려면
    등록부를 직접 읽어라(파일 텍스트를 grep 하면 주석 안의 같은 문자열까지 세어 또 갈린다):

        uv run python -c "import collections, importlib; \
                   m = importlib.import_module('tests.unit.test_clock_injection_convention'); \
                   print(collections.Counter(c for w in m._TIMESTAMP_WRITERS.values() for c in w.values()))"

    마지막 `dead` 였던 `PostgresAdminMemberRepository._insert` 는 2026-08-01 Member 전환에서
    그 파일과 함께 사라졌다. 그 뒤로 이 테스트가 **재는 대상이 없으면** 초록의 뜻은 "위반 0" 이
    아니라 "대상 0" 이다(규약 §3 의 첫 번째 구별). 지우지 않고 두는 이유는 다음에 dead
    쓰기를 등록하는 사람이 검사기를 새로 짜지 않게 하기 위해서다.

    NOTE **이름 일치로 잰다.** `location` 에서 메서드 이름만 뽑아 `app/` 전체에서 같은
    이름의 호출을 찾는다 — 수신자 타입을 안 본다. 그래서 동명의 다른 메서드를 부르는
    코드가 생기면 오탐이 나고, 이름 대신 별칭(`getattr` · 딕셔너리 디스패치)으로 부르면
    미탐이 난다. dead 심볼을 새로 넣을 때 그 이름이 흔한 이름이면 이 방식부터 보라.
    """
    dead_symbols = {
        location.split("::")[1].split(".")[-1]
        for writers in _TIMESTAMP_WRITERS.values()
        for location, category in writers.items()
        if category == "dead" and "::" in location
    }
    callers: list[str] = []
    for path in _iter_py_files(APP_ROOT):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else (func.id if isinstance(func, ast.Name) else None)
            )
            if name in dead_symbols:
                callers.append(f"{_rel(path)}: {name}(...) 호출")
    assert callers == [], (
        "`dead` 로 분류한 타임스탬프 쓰기에 호출자가 생겼다 — 범주가 틀렸다"
        "(app/common/clock.py §5·§6, tests/unit/test_clock_injection_convention.py "
        "`_TIMESTAMP_WRITERS`).\n" + "\n".join(callers) + "\n"
        "범주를 `운영` 으로 고치고, 규약 §5·§6 과 포트 "
        "`app/core/ports/repositories/aircon_repository.py` 의 dead code 예시를 함께 갱신하라."
    )


def test_application_clock_params_default_to_utc_now() -> None:
    """usecase 의 `clock` 기본값은 `utc_now` 하나뿐 — 인라인 lambda 금지 (규약 §2).

    `datetime.now(...)` 를 기본값 자리에 인라인하면 앱 시계의 진입점이 갈려,
    "시각을 어디서 읽나"를 grep 한 사람이 일부만 본다.
    """
    offenders: list[str] = []
    for path in _iter_usecase_files():
        tree = ast.parse(path.read_text())
        for class_name, _arg, default in _clock_params(tree):
            where = f"{_rel(path)}: {class_name}.__init__"
            if default is None:
                offenders.append(f"{where}: clock 에 기본값이 없다 — `= utc_now` 로 둔다")
            elif not (isinstance(default, ast.Name) and default.id == "utc_now"):
                offenders.append(f"{where}: clock 기본값이 `{ast.unparse(default)}` — `utc_now` 여야 한다")
    assert offenders == [], (
        "clock 주입 규약 위반(app/common/clock.py §2 — `clock: Callable[[], datetime] = utc_now`):\n"
        + "\n".join(offenders)
    )


def test_clock_injection_lives_only_in_application_layer() -> None:
    """시계는 usecase 한 레이어에만 산다 — domain·ports·adapters 는 `now` 를 인자로 받는다 (규약 §3).

    clock 이 두 레이어에 생기면 다음 엔티티가 어느 쪽을 베낄지 모른다
    (`assign_hub_usecase`·`update_aircon_usecase` 생성자 주석이 그 근거다).

    NOTE 이건 **생성자 주입 형태**만 잰다. 어댑터가 `datetime.now()` 를 직접 부르는
    자리는 여기 안 걸린다(규약 §3 의 사정거리 문단 참조) — 그쪽은 사람이 봐야 한다.
    """
    offenders: list[str] = []
    for root in (DOMAIN_ROOT, PORTS_ROOT, ADAPTERS_ROOT):
        for path in _iter_py_files(root):
            if path.name in _CLOCK_PARAM_EXEMPT_FILES:
                continue
            tree = ast.parse(path.read_text())
            for class_name, _arg, _default in _clock_params(tree):
                offenders.append(f"{_rel(path)}: {class_name}.__init__")
    assert offenders == [], (
        "domain/ports/adapters 가 clock 을 주입받는다 — `now: datetime` 를 인자로 받아야 한다"
        "(app/common/clock.py §3):\n" + "\n".join(offenders)
    )


def test_clock_attribute_spelling_does_not_spread() -> None:
    """속성 철자는 `self.clock` — `self._clock` 은 동결 인벤토리 안에서만 (규약 §2).

    철자가 둘이면 다음 사람이 어느 쪽을 베낄지 모른다. `self.clock` 쪽이 다수였고
    #5·#6 이 만질 파일들이 그쪽이라 정본으로 세웠다. `_clock` 쪽은 그 파일 자체가 주입
    의존 전부에 `_` 를 붙이는 스타일이라 현상 유지한다 — 늘리지는 않는다.

    NOTE **어느 쪽이 몇 개인지는 여기 안 적는다.** 이 테스트가 재는 것은 개수가 아니라
    두 규칙(`_clock` 이 인벤토리 밖으로 안 번진다 · 한 파일에 두 철자를 안 섞는다)이라,
    산문에 적은 숫자는 아무도 안 재는 채로 썩는다. `_clock` 쪽 목록의 정본은 아래
    `_UNDERSCORE_CLOCK_FILES` 다(동결 인벤토리 — 달라지면 이 테스트가 빨개진다).
    """
    spread: list[str] = []
    mixed: list[str] = []
    for path in _iter_usecase_files():
        spellings = _self_clock_spellings(ast.parse(path.read_text()))
        if len(spellings) > 1:
            mixed.append(f"{_rel(path)}: `self.clock` 과 `self._clock` 이 한 파일에 섞였다")
        if "_clock" in spellings and _rel(path) not in _UNDERSCORE_CLOCK_FILES:
            spread.append(f"{_rel(path)}: 새 `self._clock` — 정본 철자는 `self.clock` 이다")
    assert mixed == [], "한 파일이 두 철자를 쓴다(app/common/clock.py §2):\n" + "\n".join(mixed)
    assert spread == [], (
        "`self._clock` 이 동결 인벤토리 밖으로 번졌다(app/common/clock.py §2):\n" + "\n".join(spread)
    )


def test_wall_clock_reads_outside_injection_do_not_grow() -> None:
    """domain·ports·application 의 벽시계 직접 읽기는 늘지 않는다 (규약 §3).

    주입된 clock 대신 `datetime.now()`/`utc_now()` 를 그 자리에서 부르면, 테스트가
    시각을 고정할 수 없고 "시각을 어디서 읽나"의 답이 또 갈린다. 아래 인벤토리에 든
    자리는 각 엔티티 항목이 정리한다 — 이 래칫은 **새로 생기는 것**을 막는다.

    NOTE adapters·common 은 이 인벤토리 밖이다. 여기 개수를 적어 두면 그 숫자는 아무도
    안 재는 채로 썩는다 — 세려면 규약 §3 의 사정거리 문단에 있는 grep 을 그때그때
    돌려라.
    """
    measured: dict[str, int] = {}
    for path in _iter_py_files(DOMAIN_ROOT) + _iter_py_files(PORTS_ROOT) + _iter_usecase_files():
        count = sum(1 for node in ast.walk(ast.parse(path.read_text())) if _is_wall_clock_call(node))
        if count:
            measured[_rel(path)] = count
    assert measured == _WALL_CLOCK_READS, (
        "core(domain·ports·application) 의 벽시계 직접 읽기 인벤토리가 달라졌다"
        "(app/common/clock.py §3).\n"
        f"  기대: {dict(sorted(_WALL_CLOCK_READS.items()))}\n"
        f"  실측: {dict(sorted(measured.items()))}\n"
        "늘었다면 주입된 clock 을 쓰도록 고쳐라. 줄였다면 이 인벤토리에서 지워라."
    )


def test_no_clock_port_exists() -> None:
    """`app/core/ports/` 아래 공용 clock 포트를 세우지 않는다 (규약 §1).

    시각은 외부 시스템이 아니라 프로세스 능력이다. 포트로 올리면 포트·어댑터·
    container 배선·테스트 더블이 한 벌씩 늘 뿐이다.
    """
    port_files = [p.name for p in _iter_py_files(PORTS_ROOT) if "clock" in p.stem]
    assert port_files == [], "clock 포트를 새로 만들지 않는다(app/common/clock.py §1):\n" + "\n".join(
        port_files
    )
