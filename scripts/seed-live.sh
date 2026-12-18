#!/usr/bin/env bash
# 대시보드 live 테스트용 seed.
#
# 넣는 것: 매장 1 + 플랫폼 admin 1 + 기기 대장 3 + 미배정 허브 1 + 미배정 노드 2(센서/IR) + 센서 리딩 3
# 허브 배정/에어컨 생성/페어링은 SQL이 아니라 실제 API 호출로 진행한다 (그 자체가 스모크).
#
# 멱등: 고정 UUID + ON CONFLICT DO NOTHING. 리딩은 delete 후 현재 시각 기준 재삽입.
# 사용: ./scripts/seed-live.sh           # seed
#       ./scripts/seed-live.sh --reset   # seed로 만든 행 전부 삭제 (API로 만든 파생물 포함)
set -euo pipefail

PSQL=(sudo docker exec -i tempio-postgres psql -U tempio -d tempio -v ON_ERROR_STOP=1)

STORE_ID="019700aa-0000-7000-8000-000000000001"
MEMBER_ID="019700aa-0000-7000-8000-000000000002"
HUB_ID="019700aa-0000-7000-8000-000000000011"
SENSOR_NODE_ID="019700aa-0000-7000-8000-000000000021"
IR_NODE_ID="019700aa-0000-7000-8000-000000000022"
ADMIN_EMAIL="${ADMIN_EMAIL:?ADMIN_EMAIL 환경변수로 관리자 이메일을 준다}"

if [[ "${1:-}" == "--reset" ]]; then
  "${PSQL[@]}" <<SQL
begin;
delete from sensor_readings where node_id in ('${SENSOR_NODE_ID}', '${IR_NODE_ID}');
delete from device_commands where aircon_id in (select id from aircons where store_id = '${STORE_ID}')
   or node_id in ('${SENSOR_NODE_ID}', '${IR_NODE_ID}') or hub_id = '${HUB_ID}';
delete from control_policies where store_id = '${STORE_ID}';
update nodes set aircon_id = null where id in ('${SENSOR_NODE_ID}', '${IR_NODE_ID}');
delete from aircons where store_id = '${STORE_ID}';
delete from nodes where id in ('${SENSOR_NODE_ID}', '${IR_NODE_ID}');
delete from hubs where id = '${HUB_ID}';
-- 대장은 배치를 지운 뒤에 지운다 (복합 FK 방향).
delete from devices where mac_address in ('AA:BB:CC:DD:EE:01', 'AA:BB:CC:DD:EE:11', 'AA:BB:CC:DD:EE:12');
delete from comfort_feedback where store_id = '${STORE_ID}';
delete from memberships where store_id = '${STORE_ID}';
delete from members where id = '${MEMBER_ID}';
delete from stores where id = '${STORE_ID}';
commit;
SQL
  echo "reset 완료"
  exit 0
fi

"${PSQL[@]}" <<SQL
begin;

insert into stores (id, name, address, region, store_type, status, floor_area_m2)
values ('${STORE_ID}', '그린고래 데모 매장', '서울시 강남구 역삼동 123-45', '서울 강남구', 'CAFE', 'ACTIVE', 66.0)
on conflict (id) do nothing;

-- oauth_subject를 'pending:<email>'로 두면 Supabase 구글 첫 로그인 시 자동 바인딩된다
insert into members (id, email, name, oauth_provider, oauth_subject, is_platform_admin, status)
values ('${MEMBER_ID}', '${ADMIN_EMAIL}', '관리자', 'google', 'pending:${ADMIN_EMAIL}', true, 'active')
on conflict (id) do nothing;

-- 기기 대장. 배치(hubs·nodes)보다 먼저 들어가야 한다 — 복합 FK가 (mac_address, 종류) 쌍을
-- 물고 있어서, 대장 줄 없이 아래 두 insert를 하면 foreign key violation이다.
-- 종류 값은 배치 쪽과 글자까지 같아야 한다.
insert into devices (mac_address, device_type, note)
values
  ('AA:BB:CC:DD:EE:01', 'HUB',         'seed-live'),
  ('AA:BB:CC:DD:EE:11', 'SENSOR_NODE', 'seed-live'),
  ('AA:BB:CC:DD:EE:12', 'IR_NODE',     'seed-live')
on conflict (mac_address) do nothing;

-- store_id NULL = 미배정 허브 (허브 배정 API의 입력이 된다)
insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
values ('${HUB_ID}', null, '데모 허브', 'AA:BB:CC:DD:EE:01', '1.0.0', 'ONLINE', now())
on conflict (id) do nothing;

-- aircon_id NULL = 미배정 노드 (페어링 API의 입력이 된다)
insert into nodes (id, aircon_id, hub_id, name, mac_address, node_type, firmware_version, status, last_seen_at)
values
  ('${SENSOR_NODE_ID}', null, '${HUB_ID}', '홀 센서', 'AA:BB:CC:DD:EE:11', 'SENSOR_NODE', '1.0.0', 'ONLINE', now()),
  ('${IR_NODE_ID}',     null, '${HUB_ID}', '홀 IR',  'AA:BB:CC:DD:EE:12', 'IR_NODE',     '1.0.0', 'ONLINE', now())
on conflict (id) do nothing;

-- 리딩은 항상 현재 시각 기준으로 재삽입 (멱등 + 신선)
delete from sensor_readings where node_id = '${SENSOR_NODE_ID}';
insert into sensor_readings (id, node_id, temperature, humidity, extra, measured_at)
values
  (gen_random_uuid(), '${SENSOR_NODE_ID}', 25.3, 47.0, '{"co2_ppm": 620, "illuminance_lux": 310}', now()),
  (gen_random_uuid(), '${SENSOR_NODE_ID}', 25.6, 46.0, '{"co2_ppm": 645, "illuminance_lux": 305}', now() - interval '10 minutes'),
  (gen_random_uuid(), '${SENSOR_NODE_ID}', 25.1, 48.0, '{"co2_ppm": 598, "illuminance_lux": 298}', now() - interval '20 minutes');

commit;
SQL

echo ""
echo "=== seed 결과 ==="
"${PSQL[@]}" -c "select 'stores' t, count(*) from stores
union all select 'members', count(*) from members
union all select 'devices(대장)', count(*) from devices
union all select 'hubs(미배정)', count(*) from hubs where store_id is null
union all select 'nodes(미배정)', count(*) from nodes where aircon_id is null
union all select 'sensor_readings', count(*) from sensor_readings;"
