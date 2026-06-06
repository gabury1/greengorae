# 2026-06-06 DB 커버리지 재검토 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 사용자 요청: `../web-dashboard`, `../mobile-app`의 모든 문서 요구사항을 현재 백엔드 DB 설계가 담을 수 있는지 다시 판단
- 직전 판단: 현재 DB 설계는 핵심 뼈대는 담지만 `comfort_feedback`, `manual_overrides`, `control_events`, `store_energy_assumptions`, `savings_events`, `savings_estimates`, command audit, `store_zones`, `ac_profiles`, PIN credential 등이 빠졌다고 보고했다.
- 사용자는 이 판단 중 일부가 MVP 의도와 다르다고 지적했고, 사용자의 정책 결정을 반영해 다시 검토하라고 요청했다.

## 사용자가 바로잡은 기준

1. `comfort_feedback`에 `너무 더워요`, `너무 추워요`, `자동제어 잠시 중지`를 같이 넣을 수 있지 않느냐고 질문했다.
2. 현재 DB에는 `control_decisions`와 `device_commands`가 있으므로, 어떤 이유로 동작시켰는지 기록할 수 있다고 지적했다.
3. 절감 추정은 현재 테이블만으로도 가능하지 않느냐고 지적했다.
4. 대시보드 장치 등록은 현재 `hubs`, `nodes`, `aircons`로 하면 되는 것 아니냐고 지적했다.
5. PIN 흐름은 치우고, 소셜 로그인 + invite code 로직으로 덮어쓴다고 이미 정했다고 재확인했다.
6. AC/zone은 `1 AC = 1 zone` 강제가 아니라고 재확인했다.
7. 하드웨어 노드, 예를 들어 IR 노드나 센서 노드가 어느 위치에 달려 있는지 식별 이름이 고려되지 않은 것 같고 추가가 필요한지 물었다.

## 재검토 판단

### PIN

- 사용자의 기준이 맞다.
- 최신 MVP 방향은 소셜 로그인과 invite code membership으로 전환하는 것이므로, 이전 approved auth draft에 남아 있는 PIN setup/login은 legacy draft로 취급한다.
- 따라서 PIN credential 테이블은 현재 MVP DB 누락으로 분류하지 않는다.

### AC/zone

- 사용자의 기준이 맞다.
- `1 AC = 1 zone`은 모바일 디자인 문서의 사용자-facing 표현 방향이지, 현재 DB에 반드시 `store_zones` 테이블을 넣어야 한다는 의미로 강제하면 안 된다.
- MVP에서는 `aircons.name` 또는 `aircons.install_location`을 zone-like display label로 사용할 수 있다.
- 다만 나중에 한 에어컨이 여러 센서와 매핑되거나, 매장 구역이 에어컨과 독립적으로 관리되면 `store_zones`를 추가할 수 있다. 현재 MVP 필수 누락은 아니다.

### 대시보드 장치 등록

- 큰 방향에서는 사용자의 말이 맞다.
- 현재 `hubs`, `nodes`, `aircons`로 장치 등록의 중심 구조는 만들 수 있다.
- 다만 web-dashboard 문서는 `hardware_id`, `label`, `install_note`, 등록 직후 `unknown` 상태를 요구한다.
- 현재 설계는 `mac_address`, `firmware_version`, `status = ONLINE/OFFLINE/PROVISIONING`, `aircons.install_location` 중심이라 API 계약과 이름/상태값이 다르다.
- 새 테이블은 필수는 아니지만, 필드 보강 또는 명명 매핑은 필요하다.
- 특히 사용자가 지적한 위치 식별 이름은 `nodes`에도 직접 있어야 한다. `aircons.install_location`만으로는 센서 노드와 IR 노드 각각의 실제 설치 위치를 구분하기 어렵다.

### 위치 식별 이름

- 추가하는 것이 맞다.
- 후보 필드:
  - `nodes.display_name` 또는 `nodes.position_label`: 화면/API용 짧은 이름. 예: `홀 중앙 센서`, `1번 에어컨 IR`
  - `nodes.install_location`: 실제 설치 위치 상세. 예: `홀 중앙 천장`, `카운터 오른쪽 벽면`
  - `nodes.install_note`: 설치 메모. 예: `에어컨 1번과 페어링`
- `hubs`에도 `display_name` 또는 `install_location`이 있으면 대시보드에서 `카운터 허브` 같은 표현이 가능하다.
- DB 설계 문서에는 최소한 `nodes.name` 또는 `nodes.position_label`을 추가하는 것이 좋다.

### comfort_feedback에 manual override를 같이 넣는 방안

- 가능은 하지만 권장하지 않는다.
- `너무 더워요/너무 추워요`는 감각 피드백이다. 보통 `feedback_type`, 현재 온습도, optional message, 생성자, 생성시각 정도면 된다.
- `자동제어 잠시 중지`는 상태를 가진 제어 override다. `duration_mode`, `duration_min`, `override_temperature_c`, `starts_at`, `ends_at`, `status`, active override 1개 제약이 필요하다.
- 둘을 `comfort_feedback` 하나에 넣으면 nullable 컬럼이 많아지고, active override 충돌 제약이 불명확해진다.
- MVP를 단순화하려면 테이블명을 `store_user_actions`처럼 넓히고 `action_type`으로 통합할 수는 있지만, 그러면 feedback과 override의 제약이 약해진다.
- 재검토 결론: `comfort_feedback`과 `manual_overrides`는 분리하는 편이 맞다. 단, 둘 다 user-facing recent event를 만들 수 있다.

### control_decisions/device_commands와 control_events

- 사용자의 지적은 절반은 맞다.
- `control_decisions`는 자동제어 알고리즘이 왜 판단했는지 기록한다.
- `device_commands`는 실제 명령 발행과 ACK 상태를 기록한다.
- 따라서 내부 디버깅 기준의 원인 추적은 두 테이블로 어느 정도 가능하다.
- 하지만 모바일 앱의 Recent Events는 raw command id, ACK payload, technical log를 숨기고 사용자에게 의미 있는 문장과 상세 row를 보여줘야 한다.
- 이 사용자-facing 타임라인을 매번 `control_decisions` + `device_commands` + `comfort_feedback` + `manual_overrides`에서 조합할 수도 있지만, pagination, 안정적인 문구, 이벤트 종류 관리를 생각하면 별도 `control_events` 또는 `recent_events` 테이블이 더 낫다.
- 재검토 결론: `control_events`는 "동작 이유" 저장용이라기보다 user-facing/operation-facing event timeline용이다. 반드시 첫 migration에 넣을지는 선택이지만, 앱 Recent Events를 API로 안정적으로 내려주려면 추가하는 편이 좋다.

### 절감 추정

- 사용자의 말처럼 현재 DB만으로도 단순 추정은 가능하다.
- 가능한 계산:
  - `device_commands` 또는 `control_decisions`에서 절감 목적 동작 시간을 추정
  - `aircons.rated_kw`와 active `aircons` 개수 또는 `stores.aircon_count`를 곱해 estimated kWh 계산
  - `control_policies`, `stores.business_hours`, `weather_readings`, `sensor_readings`를 보조 근거로 활용
- 다만 문서가 요구하는 `savings_estimates`, `savings_events`, `store_energy_assumptions`는 추정값을 저장/감사/재조회하기 위한 구조다.
- MVP에서 매 요청마다 계산해도 된다면 별도 테이블 없이 시작할 수 있다.
- 단, 대시보드/앱에서 같은 숫자와 같은 근거를 안정적으로 보여주고, 추정값 산식 버전을 남기려면 별도 집계/근거 테이블이 필요해진다.
- 재검토 결론: "절감 추정이 불가능하다"는 이전 표현은 과했다. 현재 DB로 계산은 가능하다. 다만 저장된 추정 결과와 근거 이벤트를 제품 기능으로 보장하려면 추가 테이블이 좋다.

## 수정된 커버리지 판단

- 현재 DB로 충분히 가능한 범위:
  - 소셜 로그인 기반 member 식별
  - invite code 기반 membership 생성
  - access/refresh token 세션 관리
  - 매장 기본정보와 권한
  - 에어컨/허브/노드 기본 등록
  - 온습도 센서 저장
  - 자동제어 정책과 판단 기록
  - device command와 ACK 추적
  - 단순 절감 추정 계산

- 현재 DB로 가능하지만 필드 보강이 필요한 범위:
  - 대시보드 장치 등록: `nodes`/`hubs`에 표시 이름, 설치 위치, 설치 메모 필요
  - command audit: `device_commands`에 `created_by_email`, IP/user-agent/request id 등을 직접 추가하거나 별도 audit 테이블 필요
  - 대시보드 API 상태값: 현재 `ONLINE/OFFLINE/PROVISIONING`과 dashboard의 `online/offline/unknown/mixed` 매핑 필요

- 별도 테이블을 권장하는 범위:
  - `comfort_feedback`
  - `manual_overrides`
  - `control_events` 또는 `recent_events`
  - 저장형 절감 추정을 원하면 `savings_events`, `savings_estimates`
  - 실측 전력량 단계에서는 `energy_meters`, `energy_readings`

- 현재 MVP 누락에서 제외할 항목:
  - PIN credential
  - `1 AC = 1 zone` 강제 전제의 `store_zones`

## 검토했다 접은 대안

- `comfort_feedback`에 manual override까지 합치는 통합 테이블:
  - 장점: 테이블 수 감소.
  - 단점: 피드백과 override의 제약이 다르고 active override 1개 제약이 애매해진다.
  - 결론: 권장하지 않는다.
- 절감 추정 테이블을 무조건 추가:
  - 장점: 대시보드/앱 같은 숫자, 감사 가능성, 근거 이벤트 관리.
  - 단점: 현재 MVP에서는 계산식이 단순하고 산식이 바뀔 수 있어 과할 수 있다.
  - 결론: 첫 구현은 계산형으로 시작 가능. 제품/파일럿에서 숫자 일관성이 중요해질 때 저장형 테이블 추가.
- `store_zones`를 강제 추가:
  - 장점: 모바일 zone UI와 직접 매핑.
  - 단점: 사용자가 `1 AC = 1 zone` 강제가 아니라고 재확인했고 현재 `aircons` label로 충분히 시작 가능.
  - 결론: MVP 필수에서 제외.

## 막힌 점

- 현재 DB 설계 문서에 바로 반영할지는 사용자의 명시 요청을 기다려야 한다.
- 현재 문서는 이미 수정된 상태(`docs/database/web-app-db-design.md` modified)가 있어, 추가 수정 전에는 어떤 변경이 사용자 의도인지 확인해야 한다.

## 다음 단계

1. 사용자에게 재검토 결과를 보고한다.
2. 문서 반영을 요청받으면 `docs/database/web-app-db-design.md`의 Coverage Review와 테이블 정의를 수정한다.
3. 수정 후보:
   - `nodes`에 위치 식별 이름 필드 추가
   - `hubs`에 표시명/설치 위치/설치 메모 후보 추가
   - `device_commands` audit 필드 추가 여부 결정
   - PIN과 `1 AC = 1 zone`을 누락 항목에서 제거
   - 절감 추정은 "현재 DB로 계산 가능하나 저장형 추정은 후속"으로 문구 수정
   - `comfort_feedback`과 `manual_overrides`는 분리 권장으로 정리
