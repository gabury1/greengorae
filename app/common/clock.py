"""시각 유틸 (크로스커팅) — 앱 시계의 단일 진입점이자 clock 주입 규약의 정본.

현재 UTC 시각을 반환하는 단일 진입점. 코드가 datetime.now 를 직접 부르지 않고
이걸 거치게 해서, usecase 의 clock 주입 기본값으로 쓰거나 테스트에서 시각을
고정(monkeypatch)할 여지를 남긴다.

앱 전역 관심사이므로 특정 도메인(auth 등) 파일이 아니라 common 에 둔다.

────────────────────────────────────────────────────────────────────────────
clock 주입 규약 — P1-b. #5 · #6 · #7 이 이 규약을 따른다.
────────────────────────────────────────────────────────────────────────────

**이 문서는 개수를 세지 않는다.** 산문에 쓴 인구조사는 조용히 썩고, CI 에 있는
목록은 못 썩는다. 이 항목은 네 라운드 연속으로 같은 자리에서 깨졌다 — 매번 전칭
주장("유일한", "N경로", "0건", "도달하지 않는다")을 *더 구체적인* 전칭 주장으로
바꿨고, 구체적일수록 반증 표면이 넓어져 원리적으로 수렴하지 않았다. 그래서 역할을
갈랐다:

  · **무엇이 몇 개인가** → `tests/unit/test_clock_injection_convention.py` 의
    동결 인벤토리가 정본이다(`_TIMESTAMP_WRITERS` · `_WALL_CLOCK_READS` ·
    `_UNDERSCORE_CLOCK_FILES`). 목록이 달라지면 빨개진다.
  · **왜 그렇게 판정했는가** → 이 문서. 판정 기준(§4)과 그 적용(§5·§6)만 적는다.

**좌표 표기는 `파일:심볼명`이다 — line 번호를 쓰지 않는다.** line 번호를 근거로
적었더니 그 번호가 리팩터(파일 분할)와 **자기 diff**(같은 파일에 주석을 넣으면 그
아래가 밀린다)로 두 번 드리프트했다. 심볼명은 `def` 선언을 grep 해 검증
가능하고 리팩터에도 살아남는다. 심볼이 특정 못 하는 자리(스냅샷 JSON, 테스트 어서션
블록)에만 line 번호를 남기고, 그 자리엔 "line 번호는 드리프트한다 — 심볼로 다시
찾을 것"을 붙였다.

정본 C/U 슬롯이 엔티티를 받으면 `created_at`/`updated_at` 이 **DB 시계**
(`func.now()`)에서 **앱 시계**로 옮겨간다. 그 전환이 안전한 자리와 아닌 자리가
갈린다. 이 문단이 "어떤 모양으로 주입하나" 와 "어디까지 옮기나" 의 정본이다.

**⚠️ 이 항목은 시계를 실제로 옮기지 않았다.** 규약만 세운다 — 아래 §4 의 판정을
통과한 자리를 실제로 옮기는 것은 그 엔티티를 전환하는 항목의 몫이다.

## 1. 새 포트를 만들지 않는다

`app/core/ports/` 아래 공용 clock 포트를 세우지 않는다. 시각은 외부 시스템이 아니라
프로세스 능력이라 포트로 올릴 이득이 없고, 올리면 포트 · 어댑터 · container 배선 ·
테스트 더블이 한 벌씩 는다. 래칫 `test_no_clock_port_exists` 가 지킨다.

## 2. 모양은 하나 — usecase 생성자의 키워드 기본값

    class XxxUsecase:
        def __init__(self, ..., clock: Callable[[], datetime] = utc_now):
            self.clock = clock

        def execute(self, ...):
            now = self.clock()           # 기본은 execute 당 한 번 (아래 단서 참조)
            ...                          # 아래로는 `now: datetime` 를 값으로 넘긴다

**기본값 철자는 `= utc_now`. 속성 철자는 `self.clock`.**

근거는 하나다 — **점유자 1인의 철자를 규약으로 선언하지 않는다.** 두 철자가 실재할
때 다수 쪽으로 맞췄지, "인라인 lambda 가 더 낫다/못하다"를 판정한 게 아니다.
`get_store_status_snapshot_usecase` 가 혼자 `clock or (lambda:
datetime.now(timezone.utc))` 였던 것을 P1-b 에서 `= utc_now` 로 맞춘 것이 그 적용이다
(동작 변화 없음 — `UTC` 는 `timezone.utc` 의 별칭이고, 이 usecase 에 `clock=None` 을
넘기는 호출자가 없다). 속성 철자를 `self.clock` 으로 잡은 이유도 같다. 무엇보다 다음
항목들이 만질 파일이 그쪽이다: #5 RefreshToken(`refresh_token_usecase`) · #6
Member(`social_login_usecase`·`join_store_usecase`). 정본을 `self._clock` 으로 잡으면
그 항목들이 개명을 끌고 들어오거나, 안 하면 한 파일에 두 철자가 섞인다.

device 계열 usecase 의 `self._clock` 은 **개명하지 않는다.** 그 파일들은 주입 의존을
`_` 접두사로 쓴다(`self._hub_service` 등) — 거기서 `clock` 만 벗기면 그 파일 안의
철자가 오히려 갈린다. 그래서 규칙은 두 줄이다:
  · 새 usecase 는 `self.clock`.
  · **한 파일 안에서 두 철자를 섞지 않는다** — 이미 `_clock` 인 파일은 그대로 둔다.
어느 파일이 `_clock` 인지의 정본은 래칫의 `_UNDERSCORE_CLOCK_FILES` 다(동결 인벤토리 —
늘어나면 실패한다). 여기 이름을 베껴 적지 않는다.

⚠️ **타입 주석은 아직 안 통일했다 — 래칫도 안 잰다.** 어떤 usecase 는
`clock: Callable[[], datetime] = utc_now` 이고 어떤 usecase 는 주석 없이
`clock=utc_now` 다. 래칫은 **기본값만** 재므로 이 분열은 안 걸린다. 새 코드는 위 §2
예제대로 주석을 붙여라. 기존 것을 고치는 건 이 항목의 범위가 아니었다(동작 무관·순수
표기라 각 항목이 그 파일을 만질 때 함께 붙이면 된다).

**"execute 당 한 번" 은 기본이지 불변식이 아니다.** 가장 큰 기존 소비자가 이미 안
지킨다 — `social_login_usecase.SocialLoginUsecase.execute` 는 한 execute 안에서
`self.clock()` 을 두 번 읽는다(`Member.register(now=…)` 에 한 번, `grant_tokens(now=…)`
에 한 번). 둘 다 저장 컬럼에 닿으므로 "읽기용이라 무해"도 아니다. 새 코드는 한 번만
읽되, **한 엔티티의 `created_at`/`updated_at` 짝에 서로 다른 읽기를 먹이지 않는
것**이 지켜야 할 선이다.
래칫은 이걸 재지 않는다(§3 의 사정거리 문단).

## 3. 시계는 한 레이어에만 산다 — usecase

도메인 서비스 · 엔티티 · 포트 · 어댑터는 **시계를 주입받지 않는다.** `now:
datetime` 을 인자로 받기만 한다. 근거는 이미 코드에 적혀 있다 —
`register_hub_usecase` · `update_aircon_usecase` 의 생성자 주석:
*"clock 이 두 레이어에 생기면 다음 엔티티가 어느 쪽을 베낄지 모른다."*

**이건 앞으로 만드는 자리의 규칙이지, 지금 그렇게 돼 있다는 뜻이 아니다.** 주입된
clock 이 아니라 벽시계를 직접 읽는 자리가 domain · ports · adapters · common 에 걸쳐
남아 있다. 그 목록을 여기 산문으로 복제하지 않는다 — 복제하면 썩는다:
  · domain · ports · application → 래칫 `_WALL_CLOCK_READS` 가 동결한다. **거기가 정본이다.**
  · adapters · common → 래칫 밖이다. 아래 "검사기가 안 봄" 범주에 든다. 세려면
    `grep -rn "utc_now()\\|datetime\\.now(\\|time\\.time(" app/core/adapters app/common`
    을 그때그때 돌려라. ⚠️ **이 grep 은 주석 라인과 이 파일(`clock.py`) 자신의 정의 ·
    본문까지 잡는다** — 나온 줄 수가 곧 읽기 횟수가 아니다. 사람이 걸러서 읽어라.

✅ 여기 있던 판정 하나가 2026-08-01 에 닫혔다 — `PostgresAdminMemberRepository.update_member`
가 `now = utc_now()` 로 시계를 읽어 엔티티 메서드(`member.suspend(now=…)` 등)에 먹이던
자리다. #6(Member/Membership) 전환에서 그 매핑이 응용 층(`member_mutations.member_mutation`)
으로 올라가면서 시계도 usecase 주입(`UpdateMemberUsecase.clock`)이 됐다. 같은 판에서
`create_store_invitation_usecase` 의 직접 읽기도 주입으로 올라갔다.
나머지 자리는 각자 이유가 있거나 (JWT `exp` 검증, 수신 시각 확정, 에러 응답 타임스탬프)
아직 아무도 안 만진 잔여다.

생성자 주입 형태의 예외는 `adapters/outbound/auth/supabase_dashboard_token_verifier`
의 `clock: Any = time.time` 이다. 앱 도메인 시각이 아니라 JWT `exp` 검증용 unix epoch
초라 타입부터 다르다 — 래칫이 파일 단위로 제외한다. (이 파일도 속성은 `self.clock`
이라 §2 의 철자를 grep 하면 함께 잡힌다. 앱 시계가 아니므로 §2 의 근거에 안 넣었다.)

### 래칫이 재는 범위 — 세 가지 구별을 함께 적는다

이 항목이 세운 문장이고, 다음 항목들도 이 세 줄을 지킨다:

  1. **"위반 0" 과 "검사기가 안 봄" 을 구별해 적는다.**
     검사기 사정거리 밖이면 "없다"가 아니라 "안 본다"라고 적어야 한다.
  2. **"운영 경로" 와 "코드는 있으나 안 불린다(dead)" 를 구별해 적는다.**
     dead 를 운영으로 세면 다음 사람이 점유자 0인 슬롯을 포트로 승격시킨다.
  3. **"검사기가 못 보는 형식"(셸 · SQL 파일 · 마이그레이션)은 별도 범주로 적는다.**
     Python AST 는 `scripts/*.sh` 의 히어독 SQL 을 원리적으로 못 본다. 실제로 이
     범주에서 반증이 나왔다(`scripts/seed-live.sh` — 라이브 DB 에 members INSERT).

`tests/unit/test_clock_injection_convention.py` 가 **재는 것**:
  1. `app/core/application/` 아래 `__init__` 의 `clock` 파라미터 기본값 == `utc_now`.
  2. `clock` 파라미터가 domain · ports · adapters 에 생기지 않는다(supabase verifier 제외).
  3. `app/core/ports/` 아래 `clock` 이름을 단 포트 파일이 생기지 않는다.
  4. `self._clock` 이 `_UNDERSCORE_CLOCK_FILES` 밖으로 번지지 않는다 + 한 파일에 두 철자 금지.
  5. domain · ports · application 의 **벽시계 직접 읽기 인벤토리 동결**(`_WALL_CLOCK_READS`).
  6. **타임스탬프 쓰기 경로 인벤토리 + 범주 동결**(`_TIMESTAMP_WRITERS`). 대상
     테이블은 그 dict 의 **키**다 — 여기 이름을 베껴 적지 않는다(§6 이 "이미 앱
     시계"로 판정할 때마다 늘어난다. 2026-08-01 에 `control_policies` 가 들어왔다).
     AST(`app/`) 와 원문 SQL 텍스트(`scripts/**`·`migrations/**`) 를 **둘 다** 센다.
     AST 가 보는 idiom 과 **못 보는 파이썬 idiom**(Attribute 로 한정한 row 클래스 ·
     dirty flush · 변수를 거친 `session.add`)은 래칫 docstring 에 나란히 적혀 있다.
  7. `dead` 로 분류한 쓰기에 호출자가 생기지 않는다.

**안 재는 것**: adapters · common 의 벽시계 직접 읽기(경로가 너무 넓고 정당한 자리가
섞여 있다), "execute 당 한 번", 그리고 §4·§6 의 **판정** — "어느 컬럼이 어느
시계여야 하나"는 자동으로 잴 수 없다. 그건 각 쓰기 문장 옆 주석과 포트 docstring 이
진다. 6번이 굳히는 것은 판정이 아니라 **판정의 입력**(쓰기 경로 목록과 범주)이다.
새 위반을 막고 싶으면 여기 적힌 사정거리부터 보고, 밖이면 사람이 봐야 한다.

## 4. 어디까지 옮기나 — 판정 기준 셋 (전부 만족해야 옮긴다)

  (a) 그 컬럼이 SQL 안에서 `func.now()` 와 **직접 비교**되지 않는다.
      (비교하면 앱-DB skew 만큼 시간창이 늘거나 준다)
  (b) 같은 컬럼의 **두 원천이 한 정렬/커서에 섞이지** 않는다.
      (두 시계가 섞이면 커서가 항목을 건너뛰거나 중복시킨다)
  (c) 같은 컬럼을 **다른 쓰기 경로가 계속 DB 시계로 찍지** 않는다.
      (한 컬럼이 두 시계로 갈린다 — 특히 그 값이 DTO 없이 wire 로 나갈 때)

하나라도 어기면 **그 자리는 DB 시계를 유지한다.** 유지하는 자리에는 "여기는 DB
시계다 + 왜" 를 그 쓰기 문장 옆에 남긴다 — 안 적으면 다음 사람이 통일 누락으로
보고 옮긴다.

## 5. 선례 — 이미 앱 시계인 자리 (Aircon · Member)

**쓰기 경로 목록의 정본은 이 문단이 아니라 래칫의 `_TIMESTAMP_WRITERS` 다.** 거기
있는 쓰기는 범주(운영 / dev 전용 / 비-Python / dead)와 함께 동결돼 있어, 달라지면
CI 가 빨개진다. ⚠️ 그 인벤토리가 **덮는 사정거리**(보는 idiom / 못 보는 idiom)는 래칫
모듈 docstring 에 적혀 있다 — 사정거리 밖에서 쓰면 래칫은 조용히 통과하므로, 그때는
사람이 인벤토리에 한 줄을 넣어야 한다(§3 의 첫 번째 구별). 아래는 "그래서 어떻게
판정했나"만 적는다.

### 5-1. Aircon — 파일럿에서 옮긴 자리

`postgres_aircon_repository.create` 와 `.update` 가 `created_at`/`updated_at` 을
엔티티 값으로 쓴다(`create` 는 `id` 도 — 전에는 `gen_random_uuid()`/`now()`).
운영 범주의 쓰기는 둘 다 앱 시계다. (a) 는 깨끗하다.

⚠️ (c) 는 **운영 범주 안에서만 통과**한다. `dev_seed.ensure_dev_mobile_test_data` 의
`aircons` upsert 가 `created_at`/`updated_at` 을 **안 주고**(→ `orm/device.py` 의
`server_default now()`) `on_conflict_do_update` 에서 `"updated_at": func.now()` 를
찍는다 — DB 시계다. `dev_seed` 는 dev 전용이라 판정에서 뺀다.

⚠️ **`control_policies.updated_at` 을 이 자리의 사본으로 읽지 마라.** 2026-08-01 항목 7 이
그 컬럼도 앱 시계로 옮겼지만 (c) 의 모양이 다르다 — 거긴 dev 시드뿐 아니라 **운영 쓰기
하나가 더 DB 시계**이고(신규 매장 기본 정책 INSERT), 감수 근거도 "dev 전용이라 뺀다"가
아니라 "읽는 소비자가 0" 이다. 실측과 세는 명령은 §6 의 그 컬럼 문단에 있다.

`aircons` 로 돌아와서 — **뺐지 없는 게 아니다** — `container` 가
`ensure_dev_membership_context` 를 무조건 배선하고 그 함수가
`ensure_dev_mobile_test_data` 를 부른다. 실행 게이트는 라우터가 아니라 usecase 에
있다(`DevAuthTokenUsecase.execute` 의 `if not self.enabled` ←
`settings.enable_dev_auth_token`, 기본 False). 즉 **그 env 를 켠 dev 환경에서는
도달한다.** ⚠️ `server_default now()` 를 "아무도 안 쓰니 잉여"로 보고 지우면 그
INSERT 가 `NotNullViolation` 이 되어 `POST /auth/dev-token` 이 500 이 된다.

⚠️ (b) 는 통과가 아니다. `aircons.created_at` 을 정렬 키로 읽는 곳이 있다:
  · `postgres_device_queries.PostgresDeviceQueries.find_aircons_with_nodes` —
    `order_by(aircons.c.created_at)` **단독 키**. 전환 경계에서 skew 안에 생성된 두
    행의 순서가 뒤집힐 수 있다. 목록 표시 순서라 감수했다.
  · `postgres_store_queries.PostgresStoreQueries.list_store_zone_snapshots` —
    `order_by(name asc, created_at asc, id asc)`.
    `uq_aircons_store_id_name` 때문에 2번째 키까지 갈 일이 없다.

둘 다 **정렬 단독**이고 커서가 얹혀 있지 않다. 커서가 얹힌 자리(§6 의
comfort_feedback)와는 등급이 다르다 — 정렬 단독은 "화면 순서가 한 번 흔들린다",
커서가 얹히면 "항목이 사라지거나 두 번 나온다". 그래서 (b) 를 이분값이 아니라
**정렬 단독 / 커서 얹힘**의 두 등급으로 읽는다.

🔶 **은수 판단이 필요한 자리.** 위 감수는 파일럿에서 명시 승인 없이 통과했다.
(b) 를 "정렬 단독이면 감수한다"로 규약에 굳힐지, 아니면 Aircon 도 DB 시계로
되돌릴지는 사람이 정해야 한다. 지금은 **현상 유지**(되돌리지 않음)로 두고 사실만
남긴다 — 다음 항목들은 이 문단을 근거로 "정렬 단독은 자동 통과"라고 읽지 마라.

### 5-2. Member — 이미 앱 시계다 (#6 이 재확인했다, 2026-08-01)

`Member.register(now=…)` 가 `created_at=now, updated_at=now` 를 박고, 그 `now` 는
`social_login_usecase.SocialLoginUsecase.execute` 의 `self.clock()` — 즉 **앱 시계**다.
운영 범주의 쓰기(래칫 `_TIMESTAMP_WRITERS["members"]` 참조)는 엔티티 값을 그대로
옮긴다 — 원자 `postgres_member_repository.claim` 의
`pg_insert(...).values(created_at=member.created_at, …)` + `on_conflict_do_nothing`,
그리고 정본 U `postgres_member_repository.update` 의 통짜
`update(MemberRow).values(…, created_at=…, updated_at=entity.updated_at)`.

#6 이 한 일은 **옮기기가 아니라 안 깨뜨리기**였다(아래 소비자 두 갈래를 그대로 뒀다).
채널로 갈렸던 두 어댑터가 합쳐지면서 운영 쓰기가 `claim`·`update` 둘로 줄었고,
호출자 0건이던 `PostgresAdminMemberRepository._insert`(`dead` 범주)는 그 파일과 함께
사라졌다. **범주별 개수는 여기 안 적는다** — 전 판본은 세는 명령과 그 답(`운영 4 · dev 전용 2 ·
비-Python 1 · dead 0`)을 함께 적었는데, **그 답은 쓰인 그 순간 이미 거짓이었다.** 그 줄이
들어간 커밋에서 같은 명령을 돌리면 `운영 10 · dev 전용 3 · 비-Python 2` 다(2026-08-01 실측:
`git show cf1d207:tests/unit/test_clock_injection_convention.py | grep -oE ': "(운영|dev 전용|비-Python|dead)",' | sort | uniq -c`).
합류가 깨뜨린 것이 아니다 — **명령을 한 번도 안 돌리고 손으로 셌다.** 세려면 등록부를 직접 읽어라(파일 텍스트를 grep 하면 주석 안의 같은 문자열까지
세어 또 갈린다):

    uv run python -c "import collections, importlib; \
                      m = importlib.import_module('tests.unit.test_clock_injection_convention'); \
                      print(collections.Counter(c for w in m._TIMESTAMP_WRITERS.values() for c in w.values()))"

`dead` 범주가 비어 있으면
`test_dead_timestamp_writers_are_still_dead` 는 여전히 돌지만 재는 대상이 없다("위반
0" 이 아니라 "대상 0" — §3 의 첫 번째 구별). 포트
`app/core/ports/repositories/aircon_repository.py` 의 "점유자 0인 슬롯을 만들지 마라"
는 이제 그 심볼을 **과거 사례**로 든다.

⚠️ (c) 는 **운영 범주 안에서만 통과**한다. 밖에 둘이 있다:
  · `dev_seed.ensure_dev_membership_context` — `members` upsert 가 타임스탬프를 안
    주고 `on_conflict_do_update` 에서 `"updated_at": func.now()` 를 찍는다. 제외
    근거 · 도달성 · `server_default` 를 지우면 안 되는 이유는 §5-1 과 같다(같은
    함수 한 번의 실행이 두 upsert 를 다 낸다).
  · **`scripts/seed-live.sh` — dev 시드가 아니다.** 헤더가 "대시보드 live 테스트용
    seed" 이고 `sudo docker exec -i tempio-postgres psql` 로 **라이브 DB** 에 붙어
    플랫폼 admin 행을 `created_at` 없이 INSERT 한다. 즉 **운영 DB 에도 DB 시계로
    찍힌 members 행이 실재한다.** 셸 히어독 SQL 이라 Python AST 로는 원리적으로 안
    보인다 — §3 의 세 번째 구별("검사기가 못 보는 형식")이 이 자리에서 나왔다.

그래서 `PostgresAdminQueries.list_members` 의 정렬은 **dev 에서도 운영에서도** 두
시계를 섞는다 — 판정 (c) 가 막으라고 있는 바로 그 상태다. skew 가 ms 수준이고 흔들리는
것이 목록 표시 순서뿐이라 감수하지만, **"없다"고 적지 않는다.**

**소비자는 이미 붙어 있다** — §4 (b)·(c) 를 재야 하는 등급이다:
  · wire 노출 — `dto/dashboard_response.DashboardMemberResponse` 의 `created_at`/
    `updated_at` → 스냅샷 `dashboard_get_user.json` · `dashboard_list_users.json`.
  · 정렬 키 — `postgres_admin_queries.PostgresAdminQueries.list_members` 의
    `order_by(created_at.desc(), id.desc())` + `limit`. 커서는 없고 `limit` 만이며,
    tiebreak 로 `id.desc()` 가 붙어 있다.

**#6(Member/Membership) 담당자가 "Member 는 아직 DB 시계"를 전제로 출발하면 안 된다**
— 이미 옮겨져 있고, 할 일은 옮기는 게 아니라 위 두 소비자를 깨지 않는지 재는 것이다.
✅ 그렇게 했다(2026-08-01). `PostgresAdminMemberRepository.update_member` 의
`now = utc_now()`(어댑터가 시계를 읽는 자리, §3)가 `UpdateMemberUsecase.clock` 주입으로
올라갔고, 그 값이 위 정렬 키(`created_at`)가 아니라 `updated_at` 에만 들어간다 —
`created_at` 은 U 의 통짜 UPDATE 에서도 **복원한 저장값 그대로** 되쓰인다.

## 6. DB 시계를 유지하는 자리

| 컬럼 | 쓰는 곳 | 읽는 소비자 | 어긴 기준 |
|---|---|---|---|
| `comfort_feedback.created_at` | `postgres_feedback_repository.create` (안 넣는다 → `server_default`) | `postgres_store_queries` 의 `latest_pause` 가 `created_at >= now() - make_interval(…)` · `postgres_feedback_queries` 가 `device_commands` 와 `union_all` 후 `order_by(created_at desc).limit(500)` + 커서 | (a)(b) |
| `store_invitations.created_at` | `postgres_store_invitation_repository.create` (**일부러** 안 넣는다 — `StoreInvitation.issue()` 가 앱 시계 값을 채워 오는데도 `.values()` 로 안 옮긴다) · 정본 U 는 복원한 저장값을 그대로 되쓴다 | 30초 쿨다운이 `created_at > now() - 30s` | (a) |
| `memberships.created_at` / `updated_at` | `postgres_membership_repository.create` 가 안 넣는다 → `server_default` · 정본 U 의 통짜 UPDATE 가 `updated_at=func.now()` (2026-08-02: `membership_helpers.insert_membership` 이 같은 칸에 있었는데 호출부가 0이 돼 걷혔다) | `membership_helpers.fetch_memberships` 의 `order_by(status asc, created_at desc, id desc)` · wire `DashboardMembershipResponse` | (b)(c) |
| `work_orders.created_at` / `updated_at` | `postgres_work_order_repository.schedule` (안 넣는다) | `postgres_work_order_queries` 의 `order_by(scheduled_date asc, created_at asc)` | (b) |
| `work_orders.completed_at` / `canceled_at` (**닫는 시각**) | `postgres_work_order_repository.update` 가 `func.now()` 를 찍는다 | 같은 UPDATE 가 `updated_at` 도 `func.now()` 로 찍는다 | (c) |
| `device_commands.expires_at` | `postgres_device_command_repository` 가 `now() + make_interval(…, ttl)` | `tests/integration/test_dashboard_command_expiry_db.py` 가 `abs(expires_at - (created_at + TTL)) < 2s` 를 잰다 | (a)(c) |
| `hubs.updated_at` / `nodes.updated_at` | `announce`(upsert)와 U 슬롯이 둘 다 `now()` | DTO 없이 wire JSON 으로 직행 (`dashboard_list_hubs.json` 등) | (c) |

`stores.updated_at` 은 **읽는 코드를 찾지 못했다** — 그래서 셋 다 안 어긴다고 보고,
Store 를 전환할 때 앱 시계로 옮겨도 된다(#7). ⚠️ 이건 검사기가 지키는 사실이 아니라
`grep` 한 번의 결과다(§3 의 첫 번째 구별: "위반 0" 과 "검사기가 안 봄"). #7 담당자는
`stores.updated_at` 소비자를 **다시 재고** 출발하라 — 재는 김에 쓰기 쪽도 보면
`dev_seed.ensure_dev_membership_context` 의 `stores` upsert 가 `server_default now()`
에 닿는다. 소비자가 없어 판정은 안 바뀌지만, "쓰기가 하나뿐"이라고 읽지는 마라.

**#7 결과(2026-08-01)**: `stores.updated_at` 은 **옮기지 않았다.** 정본 U 슬롯
(`postgres_store_repository.update`)이 `updated_at=func.now()` 를 그대로 쓴다 —
`Store.change_*` 가 세운 값은 `.values()` 에 안 들어간다(그 쓰기 문장 옆에 적어 뒀다).
"옮겨도 된다" 는 위 판정은 유효하지만 이 판이 행사하지 않았다는 뜻이고, 따라서
`stores` 는 아래 "이미 앱 시계인 자리" 표에 **없다**. 대신 #7 이 옮긴 컬럼은
`control_policies.updated_at` 이다(같은 판이 `update_store_temperature_range` 를
`ControlPolicyRepository.retune(..., now)` 로 옮기면서 `func.now()` → 앱 시계가 됐다).
그 줄은 아래 표에 있다.

⚠️ **`work_orders` 의 닫는 시각은 함정이 하나 더 있다.** `WorkOrder.complete()`/
`cancel()` 은 `now` 인자를 받고 **전이도 그 엔티티가 실행한다**(2026-08-02, 구
`close` → 정본 U). 그런데도 **저장소가 그 `now` 값을 `.values()` 에 넣지 않는다** —
`PostgresWorkOrderRepository.update` 는 엔티티가 **어느 시각 컬럼을 채웠는지**만 읽고
값은 `func.now()` 로 직접 찍는다(그 짝짓기의 정본이 엔티티라는 것이 요점이고, 시각의
출처는 여전히 DB 다). "인자가 있으니 앱 시계로 이으면 되겠다"로 읽고 그 `now` 를
`.values()` 에 옮기면, 같은 UPDATE 안의 `updated_at` 과 같은 행의 `created_at`
(둘 다 DB 시계)이 닫는 시각 하나와 갈린다 — 판정 (c) 다.
**이 자리는 위 표에 있고, 종착지다.**

### 이미 앱 시계인 자리 — 그 컬럼을 만지면 (b)·(c) 를 다시 재라

**쓰는 곳의 정본은 이 표가 아니라 래칫 `_TIMESTAMP_WRITERS` 다**(범주 포함). 여기엔
소비자와 판정만 적는다 — 표에 쓰기 목록을 복제하면 그쪽이 먼저 썩는다.

| 컬럼 | 읽는 소비자 | 판정 |
|---|---|---|
| `aircons.created_at` / `updated_at` | `postgres_device_queries.find_aircons_with_nodes` 단독 정렬 키 · `postgres_store_queries.list_store_zone_snapshots` 3단 정렬(2번째 키) | (a) 통과 · (b) **정렬 단독**으로 감수 — 🔶 은수 판단 대기(§5-1) · (c) 는 **운영 범주 안에서만** 통과하고 dev 전용 쓰기가 DB 시계다(§5-1) |
| `members.created_at` / `updated_at` | wire `dto/dashboard_response.DashboardMemberResponse` → 스냅샷 `dashboard_get_user.json`·`dashboard_list_users.json` · 정렬 `postgres_admin_queries.list_members` `created_at.desc(), id.desc()` + `limit` | (a)(b) 통과 · (c) 는 **운영 범주 안에서만** 통과 — dev 전용(`dev_seed`)과 비-Python(`scripts/seed-live.sh`, **라이브 DB**)이 DB 시계로 찍는다(§5-2). #6 은 "옮기기"가 아니라 "안 깨뜨리기" 작업이었고, 그렇게 끝났다(2026-08-01) |
| `refresh_tokens.created_at` / `revoked_at` (#5 에서 옮김, 2026-08-01) | **읽는 코드를 찾지 못했다.** `revoked_at` 은 값이 아니라 **존재만** 소비된다 — `RefreshToken.is_revoked()`(→ `logout_usecase`·`refresh_token_usecase`)와 부분 유니크 `uq_refresh_tokens_active_member` 의 `WHERE revoked_at is null`. `created_at` 은 wire 에도 정렬에도 안 실린다 | (a)(b)(c) 통과. ⚠️ (c) 는 처음에 **셋을 함께 옮겼기 때문에** 성립했다 — U 슬롯의 통짜 UPDATE 가 `revoked_at` 에 엔티티 값을 쓸 수밖에 없어서, 당시 원자 `issue`·`rotate` 의 선행 폐기 `func.now()` 두 문장을 같이 옮기지 않으면 한 컬럼이 두 시계로 갈렸다. **2026-08-02 로 그 두 문장 자체가 사라졌다** — 폐기가 엔티티 전이(`RefreshToken.revoke` / `.revoke_for_rotation`)로 올라가 U 슬롯을 타므로 `revoked_at` 을 SQL 로 찍는 자리가 없다. 쓰기 목록은 래칫 `_TIMESTAMP_WRITERS["refresh_tokens"]` |
| `control_policies.updated_at` (#7 이 옮겼다) | **읽는 소비자를 찾지 못했다** — 아래 문단이 세는 명령과 근거다 | (a)(b) 통과(소비자 0) · (c) 는 **운영 범주 안에서도 안 통과** — 아래 문단 |
| `sensor_readings.created_at` (배치표 §8 이 옮겼다, 2026-08-01) | **읽는 소비자를 찾지 못했다** — `sensor_readings` 를 읽는 질의는 `measured_at desc, id desc` 로 정렬하고 wire 에도 이 컬럼이 안 실린다. 판정 근거와 세는 명령은 포트 `telemetry_repository.create` docstring | (a)(b) 통과(소비자 0) · (c) 는 **운영 범주 안에서만** 통과 — dev 전용(`dev_seed`)과 비-Python(`scripts/seed-live.sh`, **라이브 DB**)이 `created_at` 을 안 줘 DB 시계로 찍는다. `members` 와 같은 모양이고, 감수 근거는 (b) 다. 쓰기 목록은 래칫 `_TIMESTAMP_WRITERS["sensor_readings"]` |
| `store_invitations.revoked_at` / `used_at` (2026-08-02 에 옮겼다) | **읽는 코드를 찾지 못했다.** 둘 다 값이 아니라 **존재만** 소비된다 — `StoreInvitation.is_revoked()`/`is_used()`(→ `ensure_usable`)와 부분 유니크 `uq_store_invitations_open_per_store_role` 의 `WHERE used_at is null and revoked_at is null`. wire 에도 안 실린다(폐기 응답이 싣는 것은 `revoked_count` 뿐이다) | (a)(b) 통과. ⚠️ (c) 는 **쓰기 경로가 하나로 합쳐졌기 때문에** 성립한다 — 구 `revoke` · 구 `issue` 의 `_revoke_open_for_reissue` · 구 `redeem` 이 각각 `func.now()` 를 발행하던 것이 정본 U 하나가 됐다. `refresh_tokens.revoked_at` 과 같은 모양이다. 밖에 남은 것은 일회성 백필 마이그레이션 `20260708_0001` 하나이며 다시 실행되지 않는다. 쓰기 목록은 래칫 `_TIMESTAMP_WRITERS["store_invitations"]` |

**`control_policies.updated_at` 판정을 실제로 잰 근거 (2026-08-01, #7).** 위 두 줄과
달리 이 컬럼은 소비자가 없어서 통과한 자리다. "없다"는 검사기가 지키는 사실이 아니라
그때 돌린 grep 한 번이므로, 세는 명령을 적는다:

    grep -rn 'control_policies' app --include=*.py

  (b) **정렬 키·커서·시간창 비교 어디에도 안 쓰인다.** 위 명령이 뱉는 줄에서
      `control_policies` 를 읽는 조회는 `postgres_store_queries` 안에 모여 있고
      (`get_settings` 의 온도범위 조인 · `get_store_detail` 의 상세 조립 · 존 스냅샷),
      그 `select()` 는 `updated_at` 을 **뽑지 않는다**. 정렬은
      `sensor_readings.measured_at` 등 다른 테이블 컬럼으로 한다. wire DTO 에도 없다 —
      `hubs`/`nodes` 가 (c) 로 막힌 이유(DTO 없이 wire 직행)가 여기엔 없다.
  (a) `func.now()` 와 **직접 비교하는 SQL 이 없다.** 이 컬럼에 닿는 문장은
      `_TIMESTAMP_WRITERS["control_policies"]` 의 쓰기 넷이 전부이고 전부 대입이다.
  (c) **통과하지 못한다 — 앱 시계와 DB 시계가 한 컬럼에 섞인다.** 운영 쓰기 중
      `retune` 만 앱 시계이고, 같은 운영 경로인
      `postgres_store_repository._insert_default_control_policy`(신규 매장 기본 정책)는
      `server_default now()` 에 맡긴다. 여기에 dev 시드 upsert(`func.now()`)와 Alembic
      백필(기존 매장 전부)까지 DB 시계다. **감수한 근거는 (b) 다** — 소비자가 0이라
      섞여도 비교할 곳이 없다. 그래서 §4 의 "하나라도 어기면 DB 시계 유지"를 이 자리는
      **어기고 옮겼다**: 배치표 §7 이 `retune(..., now)` 시그니처를 요구했고, (c) 의
      해악(두 시계가 한 정렬/wire 에서 갈림)이 소비자 0 에서는 실현되지 않는다.
      ⚠️ **소비자가 하나라도 생기면 그 순간 (c) 가 실해가 된다.** `updated_at` 을
      select 에 넣거나 wire 로 내보내려는 사람은 위 네 쓰기를 한 시계로 먼저 모아라.

## 7. 테스트에서 시각 고정

`clock=lambda: NOW` 를 생성자에 넘긴다(`tests/unit/test_auth_usecases.py` ·
`test_mobile_home.py` 가 이미 그렇게 한다). `utc_now` 를 monkeypatch 하지 마라 —
기본값은 import 시점에 바인딩되므로 이미 만들어진 usecase 에는 안 먹는다.
"""

from datetime import UTC, datetime

# `Clock = Callable[[], datetime]` 별칭을 여기 두지 않았다. 이미 여러 usecase 가 그
# 타입을 손으로 적고 있어 별칭을 세우면 점유자 없는 이름이 하나 늘 뿐이고, 통일하려면
# 그 파일들을 같이 고쳐야 해 이 항목(규약 확정)의 범위를 넘는다.


def utc_now() -> datetime:
    return datetime.now(UTC)
