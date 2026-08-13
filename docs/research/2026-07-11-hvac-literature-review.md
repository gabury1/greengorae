# HVAC/ASHRAE 문헌 리뷰 & tempio v1 자동제어 평가 (사이클 1)

- 날짜: 2026-07-11
- 수집 논문·표준·보고서: **114편** (14개 주제, Fable 워크플로 병렬 스윕)
- 별도 독립 트랙: codex(GPT 5.6) 34편 조사 + 코드 실행 재현 평가 — §5 참조
- 목적: 규칙 기반 자동제어 v1(스펙 `2026-07-11-rule-based-auto-control-design.md`)을 문헌 근거로 평가하고 개선 사이클을 돌린다.
- 주의: 아래 개별 논문 요약은 AI 웹 검색 기반 수집이다. 수치를 외부 자료에 인용하기 전에 원문 확인 필수.

## 1. 문헌상 벤치마크 요약

문헌상 규칙기반 제어(RBC)의 절감 범위: G36 표준 시퀀스 시뮬레이션 평균 31%(LBNL 2022/PNNL), 필드 실측 42-45%(ORNL 2024), 캘리포니아 리트로핏 전건물 전력 11-35%(Slipstream 2023). 개별 레버는 setpoint 1°C 상향당 냉방 7-15%(Hoyt 2015, 주거 간헐운전 ~20%, 실측 총전력 기준 ~1.1%), 데드밴드 4/5/6K 확대 시 9.6/16.4/21.2%(Ghahramani 2016), 비점유 setback 11.8-34%+(Talami 2023). MPC 대비 격차: MPC 상방은 RBC 대비 15-25%(Henze 2024) 또는 비용 17-34%(BOPTEST 2024)이나, 단순 리셋 스케줄 규칙만으로 MPC 절감을 훨씬 적은 복잡도로 재현 가능(Henze 2024)하고 IR 단방향(상태 피드백 부재)에서는 MPC 전제가 성립하지 않아 규칙 고도화가 비용-편익 우월. 신뢰 가능한 필드 실증(7일+, 전건물, 측정 베이스라인)의 기간가중 평균은 에너지 15%/비용 13%(Khabbazi 2025)이므로 대외 약속은 10-20%가 방어선. 쾌적 기준: ASHRAE 55 PMV ±0.5(PPD≤10%), 습도비 12 g/kg(이슬점 16.8°C, 22-24°C에서 RH 약 64-72%), 사이클 변동 peak-to-peak 1.1°C 이하, 드리프트/램프 15분당 1.1°C·1시간당 2.2°C 이하, 25°C까지 일시 상향 시 수용도 80%+(Aghniaey & Lawrence 2018). MPC 이득의 큰 몫이 불쾌적 30-95% 감소(BOPTEST 2024)이므로 쾌적 KPI(밴드 내 체류율, RH 게이트 초과시간)를 절감 KPI와 병행 측정해야 한다.

## 2. 평가 루브릭 (문헌 근거 17개 기준)

| # | 기준 | 가중치 | 합격 임계 | 문헌 근거 |
|---|---|---|---|---|
| 1 | 정책 밴드 내 체류율 (열쾌적 1급 KPI) | critical | 합격: 영업시간 중 존 실측 온도가 활성 정책 setpoint ±1.0°C 밴드 내 체류율 ≥90%. 우수: ≥95% 및 정책 상한+1.5°C 초과 연속시간 15분 이하. | ANSI/ASHRAE Standard 55-2020: PMV −0.5~+0.5(PPD≤10%), 0.5 clo 여름 쾌적존이 22-24°C 정책을 포함. Applied Energy 2024 (BOPTEST): 고급 제어 이득의 큰 몫이 불쾌적 30-95% 감소 — 쾌적 KPI를 1급 지표로 둘 근거. Aghniaey &  |
| 2 | 온도 변동·드리프트 한도 준수 (모드 전환 시) | major | 합격: BOOST↔ECO 등 모드 전환 이벤트 중 존 온도 변화율이 1.1°C/15min 한도를 초과하는 비율 ≤5%, 한 틱(5분)에 정책 다단계 점프 금지(1°C 계단식). 우수: 초과율 ≤1%. | ANSI/ASHRAE Standard 55-2020 시간변동 한도: 주기 15분 이하 사이클 변동 peak-to-peak 1.1°C 이하, 드리프트/램프 15분당 1.1°C, 30분당 1.7°C, 1시간당 2.2°C 이하. IR 단방향이므로 존 센서 온도 시계열 기울기로 검사. |
| 3 | 습도 상한 게이트 (RH 65% / 습도비 12 g/kg) | critical | 합격: 영업시간 중 존 RH>65% 체류시간 비율 ≤10%, RH 62-65% 근접 시 OFF/ECO 전환 지연 히스테리시스 존재. 우수: ≤5% 및 내부 판정을 절대습도(12 g/kg) 또는 이슬점(16.8°C) 기준으로 구현해 22/23/24°C 정책 간 판정 일관 | ASHRAE 62.1-2022 §5.9: 제습 설계조건 재실공간 RH 65% 이하(곰팡이 억제). ASHRAE 55-2020: 습도비 상한 12 g/kg(이슬점 16.8°C) — 22-24°C에서 RH 약 64-72% 상당. NREL/ORNL 2019: 습도 한도 정의가 냉방 에너지 예측에 가장 민감한 변수. |
| 4 | 과냉방 방지 온도 플로어 (습도 대응 시) | major | 합격: RH 게이트 발동으로 BOOST가 이어져도 존 온도가 정책 하한 22°C 도달 시 즉시 HOLD 강등하는 규칙 존재, 영업시간 중 존 온도 <22°C 체류 비율 ≤1%. 불합격: 플로어 규칙 부재 또는 <21°C 도달 이벤트 발생. | Building and Environment 2021 (고온다습 아시아 오피스 599명): 평균 작용온도 24°C 미만 과냉방에서 재실자 42.6%가 PMV<−0.5. Building and Environment 2007 (Tanabe 챔버): SET* 동일 시 RH 30-70%에서 열감각 차이 없음 — 온도로 습도를 보 |
| 5 | 습도 과잉 제습 금지 (단방향 soft gate) | minor | 합격: RH 게이트가 '65% 초과 시에만 냉방 유지/강화, 미만이면 무시'하는 단방향 soft gate로 구현(RH 하향 목표 추적 로직 없음), IR 상태 확인 불가한 제습 모드 전환 명령 미사용. 불합격: RH<60%를 능동 목표로 삼는 제어 존재. | Winkler et al. (NREL/ORNL 2019 계열): RH 목표 60%→50% 하향 시 냉방+제습 에너지 최대 65% 증가. Buildings 2025 (15(24):4470): RH 상한 60% 운용도 쾌적·건강·자재 리스크 없이 절감 가능 — 과도한 습도 목표가 과냉방 유발. |
| 6 | ECO 'higher-first' setpoint 전략 | major | 합격: RH<65% 및 컴플레인 부재 시 ECO가 H(24°C) 우선 시작 + 컴플레인 시 하향하는 로직, 영업시간 ECO 구간 평균 setpoint ≥23.5°C. 우수: 대외 절감 주장을 '1°C당 5-10%, 2°C 상향 시 10-20%'로 보수 표기(이중 장부: | Hoyt, Arens, Zhang 2015 (Building and Environment 88): 냉방 setpoint 1°C 상향당 7-15% 절감, 22.2→25°C 시 평균 29% 절감(만족도 저하 없음). Energy and Buildings 2019 (Vol.202): 주거 간헐운전 1°C당 ~20%. 실측 보정 |
| 7 | 히스테리시스/데드밴드 폭 (비대칭 광밴드) | critical | 합격: HOLD→BOOST 재냉방 트리거 ≥ 정책온도 +1.0K, BOOST 해제 ≤ 정책온도 −0.5K의 비대칭 밴드, 소프트웨어 밴드가 기기 내장 밴드(0.5-1K)보다 확실히 넓음. 불합격: 전환 밴드 <±0.5K. 우수: ECO 밴드 ±1.0-1.5K 및 밴드  | Ghahramani et al. 2016 (Applied Energy): 3K 기준 대비 4/5/6K 데드밴드로 9.6/16.4/21.2% 절감, 축소 시 −13.7~−70% 페널티. PNNL-25985 2017: deadband 확대(±0.5K→±1.7K급)+setback이 전 조치 중 절감 1위(site 7.7-16% |
| 8 | Trim & Respond 비대칭 로직과 no-op 기본 | major | 합격: 5분 틱 기본 동작이 ECO 방향 소폭 trim(≤0.5°C/틱), BOOST respond는 존 온도의 정책 상한 지속 초과 '요청'이 N틱(≥2틱) 누적될 때만 발동, 밴드 내에서는 no-op(명령 미발행)이 기본. 우수: 명령 발행이 밴드 경계 통과 시로  | ASHRAE G36 계열 (PNNL 2024: 냉방기 20%/난방기 41%, LBNL 2022: 평균 31%, ORNL 2024: 실측 45%): 천천히 완화·요청 시 빠르게 대응 구조가 20-45% 절감. Control Engineering Practice 2016: 밴드 최적화로 스위칭 49.2% 감소 — 밴드 내 무 |
| 9 | 영업시간 외 setback/보호모드 (상태머신) | critical | 합격: 영업중/마감 전 송풍/마감 후 보호모드가 모드별 setpoint·히스테리시스를 가진 명시적 상태머신으로 구현, 영업시간 외 OFF 또는 주방 28/25°C 보호냉방 스케줄 준수율 ≥99%(5분 틱 재송신 자기치유 포함). 보호냉방 3°C 밴드(28/25) 유지. | Talami et al. 2023 (Buildings 13(12):2998): 고정 setback(냉방 26/28°C)만으로 11.80% 추가 절감, 최적 선택 시 34.36%+. PNNL-25985 2017: 온도조절기 스케줄/셋포인트 6.5% — 단일 조치 최상위. G36 존 그룹 운영모드(occupied/setbac |
| 10 | 선냉(pre-cool) 설계: 얕고 짧게, 목적 명시 | minor | 합격: 선냉 목표가 정책 하한(22°C) 미만 금지(얕은 선냉), 경량 매장 기준 리드타임 30-90분, 종료 시 1°C 계단식 복귀(리바운드 방지: 30-60분에 걸쳐 단계 복귀), 목적이 kWh 절감이 아닌 쾌적 확보/피크 회피로 알고리즘·대시보드 양쪽에 명시. 피 | Turner et al. 2015 (Energy 82, LBNL): 선냉은 연간 총 냉방 전력을 항상 증가시키며 최적은 '중간 길이 창 + 얕은(23.3°C) 설정점'. Kiliccote et al. 2010 (ACEEE/LBNL): 상업건물 피크 감축 평균 13%(범위 5-15%), 소형 리테일 최고 44%. Yin 2 |
| 11 | 단주기(short-cycling) 방지: 최소 ON/OFF 홀드 | critical | 합격: 냉방 강화 명령 후 최소 2틱(10분) 반대 방향 명령 금지, OFF/setpoint 상향 후 재-ON까지 최소 1틱(5분) 유지, 존 센서 기반 추정 사이클 수 ≤2.5회/시 로깅. 불합격: 홀드 규칙 부재 또는 추정 사이클 >3.125회/시. KPI는 특정  | EA Technology/DECC 2012: run time 6분 미만 단주기에서 COP 30-40% 하락, 최소 6분 run 권고(무손실 구간 3.5-8.3분). LBNL-42175 1999: 최소 압축기 ON 4.8분, 실측 사이클률 1.6-2.5회/시(절차 가정 3.125회/시). Applied Energy 2016 |
| 12 | 제습 유효 연속가동 (습도 대응의 부분부하 품질) | major | 합격: RH 65% 초과 대응이 짧은 냉방 펄스 반복이 아니라 setpoint 1단계 하향으로 12분 이상 연속 가동을 유도하는 방식(BOOST보다 HOLD 연속 완만 냉방 우선), RH 게이트 발동 중 압축기 추정 가동률 ≥40% 유지. 불합격: 게이트 발동 구간에서 | Shirey & Henderson 2004 (ASHRAE Journal, FSEC): 압축기 가동률 40% 미만이면 순 제습량 0, 코일 젖는 시간 t_wet≈12분. FSEC 2018 실측: 저부하 최적화 가변용량 운전이 실내 RH 최대 15%p 저감 — 길고 완만한 가동이 제습의 정석. Khattar 1987: 짧은  |
| 13 | Actuation verification (IR 단방향 명령 적용 검증) | critical | 합격: SET 명령 후 15-30분 내 존 센서 온도 기울기(예: 10분간 −0.3°C 이상 하강)로 적용 여부를 추정하고, 미반응 시 재전송/알림하는 검증 루프 존재(스케줄 기반 선냉 포함), 무분별 재송신 방지(미작동 의심 시에만). 우수: 명령 미적용 미검출률 ≤ | Cool Biz 2005 평가: 첫해 사무실의 32.7%만 실제 온도 상향 — 명령·실행 괴리의 대표 사례. Henze, Kircher, Braun 2024 (J. Building Performance Simulation): 제어 고도화 전 커미셔닝(액추에이터 실동작 확인)이 선결. Slipstream 2023: 잘못 구 |
| 14 | 센서 장애 fail-safe (stale 컷 + 자기치유) | critical | 합격: 존 센서 리딩 10분 이상 stale 시 해당 존을 제어 판단에서 제외하고 fail-safe(마지막 안전 setpoint 유지 또는 정책 기본값)로 강등, 5분 틱마다 스케줄 상태 재송신(자기치유)으로 명령 유실 복구. 불합격: stale 센서 값으로 BOOST | Shinoda et al. 2021 (Energy and Buildings 231): 동일 위치 상용 센서 간 최대 1.8K 측정 차이. Yoon et al. 2019 (Building Simulation): 센서 오프셋이 에너지·미충족 시간에 유의한 영향. Sensors 2021: 주방 위치 서모스탯 1.5±0.4°C  |
| 15 | 영업시간 스케줄 정확도와 기동 정지 | major | 합격: business_hours 기반 영업시간 외 OFF 보장(재실 신호는 ECO 소프트 강등에만 사용, OFF의 하드 트리거 금지), 개점 전 고정 30-60분 선기동, 휴무/연휴 다음 영업일 리드타임 +30분 마진. 우수: '기동시각→목표 도달시각' 일별 로그를  | PNNL-25985 2017: 온도조절기 스케줄/셋포인트 6.5%, optimal start 5.9% 절감 — 스케줄 준수가 최대 단일 절감원. Kim et al. 2024 (Applied Thermal Engineering, PNNL): 관행적 재실 60-120분 전 고정 기동은 과잉, adaptive optimal s |
| 16 | 주방 존 분리와 rogue zone 억제 | major | 합격: 주방 인접 존 온도 급상승을 '조리 이벤트'로 분류해 홀 BOOST 트리거에서 감쇠(debounce)하는 규칙 + 존별 BOOST 요청 가중치/상한 존재, 주방은 28/25°C 별도 존 그룹으로 분리 운영, 홀/주방 RH 분리 판정. 우수: 마감 전 송풍이 습도 | Mudie et al. 2016 (Int. J. Low-Carbon Technologies): 주방 전력이 매장 전체의 약 63%, 조리 발열이 냉방부하 지배 요인. CalNEXT/LBNL 2025 (G36 오픈소스): rogue zone 억제 — 특정 존의 과다 요청이 시스템 전체 리셋을 지배하지 못하게 하는 시퀀스가  |
| 17 | 절감 검증 프로토콜과 데이터 적재 | major | 합격: A/B 최소 1-2주 단위, 식당 전체(주방 포함) 계측, 측정 기반 베이스라인(시뮬레이션 베이스라인 금지), 외기온(도수일) 정규화 리포트 파이프라인 존재, 5분 틱 존 온습도·외기·명령 이력을 v2 열모델 식별 가능한 스키마로 적재. 우수: 매장당 설치 시간 | Khabbazi et al. 2025 (Applied Energy 리뷰, 104편/206테스트): 7일 미만 실험은 절감률 2배 이상 과대평가(57%→22%), 일부 존 제어도 과대(27% vs 13%); 신뢰 가능 필드 평균 상업 에너지 15%/비용 13%. NREL/SR-5500-50547 2011: 식당 벤치마킹은  |

## 3. 주제별 문헌 (핵심 정량 결과)

### ASHRAE 55 열쾌적 기준 (9편)

- **ANSI/ASHRAE Standard 55 — Thermal Environmental Conditions for Human Occupancy (55-2013/2020 및 addenda)** (ASHRAE Standard, 2020) — https://en.wikipedia.org/wiki/ASHRAE_55
  - 쾌적 판정은 PMV -0.5~+0.5(PPD ≤10%)이며, Graphic Comfort Zone 사용 시 습도비 0.012 kg/kg 이하(이슬점 16.8°C, 표준기압 수증기압 1.910 kPa)를 유지해야 한다. 시간변동 한도: 주기 15분 이하의 사이클 변동은 peak-to-peak 1.1°C 이하, 드리프트/램프는 15분당 1.1°C, 30분당 1.7°C, 1시간당 2.2°C 이하. 재실자 제어 없는 상향 기류 한도는 0.8 m/s.
  - → tempio: tempio의 22-24°C 정책·5분 틱 setpoint 변경은 드리프트 한도(15분 1.1°C) 안에서 단계적으로 움직여야 하고, RH 게이트는 RH 단독보다 습도비/이슬점 기준이 표준 정합적이다.
- **Developing an Adaptive Model of Thermal Comfort and Preference (Final Report, ASHRAE RP-884)** (ASHRAE Transactions (Vol. 104, Part 1), 1998) — https://escholarship.org/uc/item/4qq2p9c6
  - 4개 대륙 160개 건물, 약 21,000건의 현장 측정·설문 데이터를 통계 분석해 적응형 쾌적 모델을 도출했다. 재실자의 열 기대·선호가 실외기후와 과거 열 이력에 따라 달라짐을 정량적으로 보였고, 이 결과가 ASHRAE 55 적응형 쾌적 기준(ACS)의 근거가 됐다.
  - → tempio: 한국 여름 식당 손님은 더운 실외에서 들어오므로 고정 22°C보다 실외온도 연동 상향(적응형)이 쾌적·절감 양쪽에 유리하다는 근거.
- **Thermal comfort in naturally ventilated buildings: revisions to ASHRAE Standard 55** (Energy and Buildings (34권 6호, pp.549-561), 2002) — https://www.sciencedirect.com/science/article/abs/pii/S0378778802000051
  - RP-884의 21,000건 데이터 기반으로 ASHRAE 55에 채택된 적응형 쾌적 기준(ACS)을 제시 — 자연환기 건물에서 실외 월평균온도에 비례해 여름철 더 높은 실내온도(80%/90% 수용률 밴드)를 허용한다.
  - → tempio: 에어컨(기계냉방) 매장인 tempio에는 ACS 직접 적용은 불가하지만, 실외온도가 높은 날 H(24°C) 쪽으로 기울이는 정책 편향의 문헌 근거가 된다.
- **Analysis of the accuracy on PMV–PPD model using the ASHRAE Global Thermal Comfort Database II** (Building and Environment (153권, pp.205-217), 2019) — https://www.sciencedirect.com/science/article/abs/pii/S0360132319300915
  - 세계 최대 쾌적 DB(Database II)로 검증한 결과 PMV의 실제 열감각(OTS) 예측 정확도는 34%에 불과(3회 중 2회 오답), 평균절대오차는 열감각 척도 1단위였으며, PPD는 불만족률을 예측하지 못했다. 공조/자연환기/혼합모드 건물 모두에서 정확도가 비슷하게 낮았다.
  - → tempio: tempio가 PMV 계산 대신 존 센서 실측 + 히스테리시스 규칙제어를 쓰는 선택을 정당화하며, 쾌적 판정은 모델보다 현장 컴플레인 피드백으로 보정해야 함을 시사.
- **Extending air temperature setpoints: Simulated energy savings and design considerations for new and retrofit buildings** (Building and Environment (88권, pp.89-96; Hoyt, Arens, Zhang — CBE Berkeley), 2015) — https://www.sciencedirect.com/science/article/abs/pii/S0360132314003023
  - EnergyPlus 시뮬레이션에서 냉방 setpoint 1°C 상향당 냉방 에너지 7-15% 절감, 28°C까지 확장 시 대부분 기후에서 35-45% 절감. 선풍기/개인제어로 쾌적 밴드를 넓히면 기후에 따라 HVAC 에너지 32-73% 절감.
  - → tempio: tempio ECO 모드에서 24°C로 1-2°C 올리는 것만으로 냉방 에너지 약 7-30% 절감 기대치를 제시하는 핵심 정량 근거.
- **Energy-Saving Potential of Extending Temperature Set-Points in a VRF Air-Conditioned Building** (Energies (13권 9호, 2160), 2020) — https://www.mdpi.com/1996-1073/13/9/2160
  - VRF 냉방 건물에서 고정 setpoint 제어 대비 PMV ±0.5 범위 기반 제어는 25.4%, ASHRAE 쾌적범위 기반 제어는 27.0% 에너지 절감 — setpoint/데드밴드 확장이 압축기 가동시간을 줄이는 방식으로 절감을 만든다.
  - → tempio: 고정 온도가 아닌 '쾌적 범위 유지'형 히스테리시스(HOLD/ECO 데드밴드 확대)가 실제 에어컨 시스템에서 25%+ 절감을 낸다는 직접 근거.
- **Sensitivity of occupant comfort models to humidity and their effect on cooling energy use** (Building and Environment (NREL, OSTI 1544530), 2019) — https://www.osti.gov/biblio/1544530
  - 습도 한도 정의 방식(습도비/이슬점, 습구온도, RH, Fanger·Gagge 모델 기반 등사면)에 따라 냉방·제습 에너지 예측이 크게 달라지며, 고효율 주택의 예측 절감량은 조사된 다른 어떤 변수보다 '가정한 습도 한도와 냉방·제습 setpoint'에 가장 민감했다.
  - → tempio: tempio의 RH 65% soft gate 임계값 선택 자체가 절감 성과를 좌우하는 1차 설계변수이므로, 게이트 방식(RH 고정 vs 이슬점 기준)을 파일럿에서 A/B 검증할 가치가 있다.
- **Effect of humidity on human comfort and productivity after step changes from warm and humid environment** (Building and Environment (42권; Waseda Univ./Tanabe 연구실), 2007) — https://www.sciencedirect.com/science/article/abs/pii/S0360132306003751
  - 30°C/70%RH 노출 15분 후 SET* 25.2°C로 고정한 4개 습도조건(RH 30/40/50/70%)에 180분 노출한 챔버 실험 — SET*가 같으면 RH 30-70% 사이에서 열감각·습도감각의 유의한 차이가 없었고, 저습도는 전이 직후 쾌(pleasantness)만 개선했다.
  - → tempio: 온도를 충분히 낮추면(체감온도 보상) RH가 다소 높아도 쾌적이 유지되므로, RH 게이트 발동 시 무조건 제습이 아니라 setpoint 소폭 하향(BOOST)으로 대응하는 tempio 설계가 타당하다.
- **Effects of elevated air speed on thermal comfort in hot-humid climate and the extended summer comfort zone** (Energy and Buildings, 2023) — https://www.sciencedirect.com/science/article/abs/pii/S0378778823001834
  - 고온다습 기후 피험자 실험에서 재실자들이 ASHRAE 55-2020 한도인 0.8 m/s에 근접하거나 그 이상의 기류를 선호했으며, ASHRAE 55-2020 Elevated Air Speed Model은 남녀 모두에서 기류의 냉각효과를 과대평가하는 것으로 나타났다.
  - → tempio: 마감 전 30분 송풍 단계에서 기류가 setpoint 상향을 일부 보상하지만, 표준 모델의 냉각효과 추정치를 그대로 믿지 말고 존 센서 실측으로 확인해야 한다.

### 습도 제어와 잠열 부하 (Humidity Control and Latent Load in Cooling) (9편)

- **ANSI/ASHRAE Standard 55 — Thermal Environmental Conditions for Human Occupancy (습도 상한 규정)** (ASHRAE Standard, 2020) — https://askhvac.ca/psychrometrics/comfort-zone-calculator.html
  - 쾌적 존의 습도 상한을 습도비(humidity ratio) 12 g/kg로 규정(하한 없음). RH 60%는 20°C에서 약 8.8 g/kg, 26°C에서 약 12.7 g/kg에 해당해, 같은 RH라도 온도에 따라 실제 수분 부하가 크게 달라진다.
  - → tempio: tempio 정책 온도 22-24°C에서 12 g/kg는 대략 RH 64-72%에 해당하므로, RH 65% soft gate는 ASHRAE 55 습도비 상한과 사실상 일치하며, 게이트를 RH 대신 절대습도(습도비) 기준으로 두면 22/23/24°C 정책 간 일관성이 좋아진다.
- **ANSI/ASHRAE Standard 62.1 — Ventilation for Acceptable Indoor Air Quality (제습 설계 조항, §5.9)** (ASHRAE Standard (62.1-2022) + ASHRAE TC 2.1 Technical FAQ, 2022) — https://www.ashrae.org/File%20Library/Technical%20Resources/Technical%20FAQs/TC-02.01-FAQ-92.pdf
  - 제습 능력이 있는 기계식 공조 시스템은 제습 설계조건에서 재실 공간 RH를 65% 이하로 제한하도록 설계해야 하며, ASHRAE는 미생물(곰팡이) 성장 억제를 위해 재실 공간 RH를 65% 미만으로 관리할 것을 권고한다.
  - → tempio: tempio의 RH 65% soft gate는 ASHRAE 62.1의 규범적 상한과 정확히 일치하는 근거 있는 임계값이므로, 식당(위생/곰팡이 민감) 맥락에서 65% 초과 시 냉방 강제 유지가 표준으로 정당화된다.
- **Sensitivity of occupant comfort models to humidity and their effect on cooling energy use (Winkler, Munk, Woods)** (Building and Environment (NREL/ORNL, OSTI 1544530), 2019) — https://www.osti.gov/biblio/1544530
  - 고효율 주택 시뮬레이션에서 냉방 에너지는 조사한 다른 어떤 변수보다 '가정한 습도 상한'과 냉방/제습 설정값에 가장 민감했다. 이 논문 계열 연구에서 전용 제습기 주택의 RH 설정을 60%→50%로 낮추면 총 냉방 에너지가 최대 65%까지 증가하는 것으로 보고됐다.
  - → tempio: tempio의 습도 게이트를 65%보다 공격적으로(예: 55-60%) 낮추면 에너지 페널티가 비선형적으로 커지므로, 65%는 '넘으면 개입, 그 아래는 방치'하는 soft gate로만 쓰고 능동 제습 목표로 확장하지 말아야 한다.
- **Optimizing Energy Efficiency and Improved Dehumidification Performance of Variable Capacity Air Conditioning Systems (Withers, FSEC-PF-473-18)** (2018 ACEEE Summer Study on Energy Efficiency in Buildings (Florida Solar Energy Center), 2018) — https://publications.energyresearch.ucf.edu/wp-content/uploads/2018/09/FSEC-PF-473-18.pdf
  - 미니/멀티스플릿만으로 냉방한 실측 주택에서 시간평균 RH>60%인 시간이 평균 61%(범위 11-86%)에 달했다. 가변용량 시스템은 고정용량 대비 냉방 에너지 19-44% 절감을 실측했고, 저부하 시 최적화된 가변용량 운전만으로 실내 RH를 최대 15%p 낮출 수 있었다.
  - → tempio: 저부하 시간대(브레이크타임, 마감 직전)에는 짧고 깊은 BOOST 사이클보다 길고 완만한 압축기 가동(HOLD 유지)이 제습에 유리하므로, RH가 게이트 근처면 on/off 사이클링 대신 연속 냉방 유지가 낫다.
- **Extending air temperature setpoints: Simulated energy savings and design considerations for new and retrofit buildings (Hoyt, Arens, Zhang)** (Building and Environment (UC Berkeley CBE), 2015) — https://www.sciencedirect.com/science/article/abs/pii/S0360132314003023
  - ASHRAE 7개 기후존의 중형 오피스 시뮬레이션에서 냉방 설정온도를 22.2°C→25°C로 올리면 평균 냉방 에너지 29%, 총 HVAC 에너지 27% 절감. 절감은 누적적이며 소폭 설정 변경도 비례적 절감을 낸다.
  - → tempio: tempio L/M/H = 22/23/24°C의 1°C 간격 하나하나가 대략 한 자릿수 후반~10%대 냉방 에너지 차이를 만들므로, ECO 모드가 쾌적 범위 내에서 상단 정책(24°C) 쪽으로 드리프트하는 것이 핵심 절감 레버다.
- **Energy saving effect and mechanism of cooling setting temperature increased by 1°C for residential buildings in different cities** (Energy and Buildings (Vol. 202), 2019) — https://www.sciencedirect.com/science/article/abs/pii/S0378778819300702
  - 7개 도시 주거 건물의 시간별 냉방부하 분석에서 냉방 설정온도(CST)를 1°C 올릴 때마다 냉방 에너지가 약 20% 감소(간헐 운전 주거 기준, 도시별 상이; 관련 유럽 연구도 1°C당 약 25% 냉방 수요 감소 보고).
  - → tempio: 간헐 운전이 많은 소형 상업공간(식당)에서도 정책 1단계 차이(22↔23↔24°C)의 에너지 격차가 크므로, 점주 대시보드에 정책별 예상 절감률을 정량 표기할 근거가 된다.
- **Research on seasonal indoor thermal environment and residents' control behavior of cooling and heating systems in Korea (Bae & Chun)** (Building and Environment 44(11), pp.2300-2307, 2009) — https://www.sciencedirect.com/science/article/abs/pii/S0360132309000973
  - 서울 주택 실측(여름 24가구, 겨울 36가구)에서 여름철 실내는 표준 쾌적 존 대비 고온·고습도비 상태였고, 에어컨을 켜는 시점의 실내 상태 대부분이 쾌적 존 밖이었다.
  - → tempio: 한국 여름은 온도뿐 아니라 습도비 초과가 상시적이므로, tempio는 온도만 만족해도 RH 게이트가 자주 발동하는 장마철 프로파일을 기본 시나리오로 설계해야 한다.
- **Quantifying householder tolerance of thermal discomfort before turning on air-conditioner** (Energy and Buildings, 2020) — https://www.sciencedirect.com/science/article/abs/pii/S0378778819316950
  - 한국 11가구의 여름(2015-2017년 6-8월) 실측에서 에어컨 가동 시점 평균 실내온도는 27.4°C로, 정부 권장 설정온도 26°C보다 높았다. 대부분 '너무 더울 때만' 에어컨을 켜는 간헐 사용 행태를 보였다.
  - → tempio: 한국 사용자는 늦게 켜고 참는 경향이 있으므로, tempio가 영업 시작 전 선냉방·선제습으로 개입하면 수동 행태 대비 쾌적 개선 여지가 크고, 개입 시점(27°C 도달 전)을 자동화하는 가치가 정량적으로 뒷받침된다.
- **Field study on occupants' subjective symptoms attributed to overcooled environments in air-conditioned offices in hot and humid climates of Asia** (Building and Environment, 2021) — https://www.sciencedirect.com/science/article/pii/S0360132321001487
  - 태국·인도네시아·싱가포르 11개 오피스, 재실자 599명 조사에서 모든 도시의 평균 실내 작용온도가 24°C 미만(과냉방)이었고, 재실자의 42.6%가 PMV < −0.5(춥게 느낌). 약 33%는 실내에서 긴팔/겉옷을 착용했다.
  - → tempio: 고온다습 아시아에서 24°C 미만 과냉방은 흔한 낭비+불쾌 패턴이므로, tempio의 습도 게이트(BOOST)가 발동해도 실내온도를 정책 하한 22°C 아래로 끌고 내려가지 않도록 온도 플로어를 강제해야 한다.

### ASHRAE Guideline 36 고성능 시퀀스 (9편)

- **Estimating ASHRAE Guideline 36 energy savings for multi-zone variable air volume systems using Spawn of EnergyPlus (Zhang, Blum, Wetter et al., LBNL)** (Journal of Building Performance Simulation (LBNL), 2022) — https://www.tandfonline.com/doi/full/10.1080/19401493.2021.2021286
  - 중형 사무건물 멀티존 VAV에서 G36 시퀀스가 기존 제어 대비 HVAC 에너지를 평균 31% 절감(기후·조건에 따라 범위 넓음). Spawn(EnergyPlus+Modelica)로 제어 시퀀스를 그대로 모델링해 산출.
  - → tempio: 표준화된 리셋+요청 기반 규칙만으로 30%대 절감이 가능함을 보여줘, tempio가 ML 없이 규칙제어 v1로 시작하는 전략을 정당화한다.
- **Energy Saving Estimation of ASHRAE Guideline 36 Supervisory Setpoint Reset Controls in a Commercial Large Office Building (Lu & Chen, PNNL)** (ASHRAE Transactions Vol.130 (2024 ASHRAE Annual Conference, PNNL), 2024) — https://www.pnnl.gov/publications/energy-saving-estimation-ashrae-guideline-36-supervisory-setpoint-reset-controls
  - 시카고 대형 사무건물 에뮬레이터에서 G36 감독형 setpoint reset이 기존 제어 대비 난방기 최대 41%, 간절기 18%, 냉방기 20% 절감. 공조측+플랜트측 전략을 결합하면 개별 절감 합보다 큰 시너지 확인.
  - → tempio: tempio도 설정온도 정책·히스테리시스·RH 게이트·마감 송풍을 개별 기능이 아닌 결합 시퀀스로 평가해야 시너지를 얻는다는 근거.
- **Energy performance evaluation of the ASHRAE Guideline 36 control and reinforcement learning–based control using field measurements (ORNL)** (Energy and Buildings (ORNL 현장 실측), 2024) — https://www.sciencedirect.com/science/article/abs/pii/S0378778824011216
  - ORNL 상업건물 테스트 시설 현장 실측에서 G36 제어가 기존 제어 대비 시간평균 HVAC 에너지 45% 절감. RL 제어는 G36 대비 추가 12% 우위였으나 학습·인프라 비용이 큼.
  - → tempio: 잘 만든 규칙제어(G36)가 절감의 대부분(45%)을 가져가고 RL의 추가분은 12%에 그침 — tempio v1은 규칙제어로 충분히 가치 입증 가능.
- **Simulation-based assessment of ASHRAE Guideline 36, considering energy performance, indoor air quality, and control stability (Faulkner et al., PNNL)** (Building and Environment Vol.240 (PNNL), 2023) — https://www.sciencedirect.com/science/article/abs/pii/S0360132323003980
  - 중형 사무건물 Modelica VAV 모델에서 G36의 절감이 주로 급기온도×온수 제어 상호작용에서 나옴을 확인. 단, 로컬 피드백 루프를 튜닝하지 않으면 제어 불안정(진동)이 발생해 튜닝이 필수이며, 환기 절감과 실내공기질(바이러스 전파) 간 트레이드오프 존재.
  - → tempio: tempio의 5분 틱 히스테리시스 임계값도 매장별 튜닝 파라미터로 노출하고 short-cycling을 모니터링해야 한다는 직접 근거.
- **Field Demonstration of ASHRAE Guideline 36-2018 High-Performance Sequences of Operation for HVAC Systems (Slipstream, Minnesota DOC CARD)** (Minnesota Department of Commerce CARD 최종보고서 (Slipstream), 2023) — https://mn.gov/commerce-stat/energy/cards-2/187281/187281_slipstream_ashrae_guideline36_final_report_ada.pdf
  - 보고서가 인용한 캘리포니아 G36 리트로핏 실증에서 건물 전체 전기 11-35% 절감. 다만 노후 설비, 제어업체 교육 부족, 엔지니어링 감독 부재 시 시퀀스가 잘못 구현되어 일부 현장은 에너지가 오히려 증가.
  - → tempio: IR 단방향이라 피드백 없는 tempio는 '명령이 실제 적용됐는지'를 존 온도 반응 추세로 검증하는 규칙이 없으면 절감이 역전될 수 있음을 경고.
- **Extending air temperature setpoints: Simulated energy savings and design considerations for new and retrofit buildings (Hoyt, Arens, Zhang, UC Berkeley CBE)** (Building and Environment (UC Berkeley CBE), 2015) — https://www.sciencedirect.com/science/article/abs/pii/S0360132314003023
  - 냉방 설정온도를 22.2°C→25°C로 올리면 냉방에너지 평균 29%, 총 HVAC 27% 절감(만족도 저하 없음). 팬/개인제어로 18.3-27.8°C까지 밴드를 넓히면 기후에 따라 HVAC 32-73% 절감.
  - → tempio: tempio 정책을 L(22)에서 M/H(23-24)로 조건부 상향하는 것이 1°C당 약 10% 수준의 가장 싼 절감 레버라는 정량 근거.
- **Energy savings from temperature setpoints and deadband: Quantifying the influence of building and system properties on savings (Ghahramani et al.)** (Applied Energy, 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0306261915016888
  - EnergyPlus 사무건물 3종 분석에서 기준 3K 데드밴드 대비 4/5/6K 데드밴드 선택 시 평균 9.6/16.4/21.2% 절감(0/1/2K로 좁히면 -70/-34.9/-13.7%로 손해). 일별 최적 설정온도 22.5±2°C/±3°C 선택 시 12.7%/16.4% 절감, 소형 사무건물은 10.1-37.0%.
  - → tempio: tempio 히스테리시스 폭을 좁게(±0.5°C) 잡으면 절감을 크게 잃는다 — HOLD/BOOST/ECO 밴드를 ±1°C 이상으로 넓히라는 정량 근거.
- **Evaluating common supply air temperature setpoint reset strategies with varying occupancy patterns and behaviours** (Building and Environment, 2024) — https://www.sciencedirect.com/science/article/pii/S0360132324009715
  - 재실 패턴·행동 변동 하에서 G36형 trim & respond 급기온도 리셋을 포함한 통상 리셋 전략 비교: T&R SAT 리셋의 팬 에너지는 기준 대비 -0.15%~+6.9%로 조건에 따라 오히려 증가 가능 — 리셋 전략 성능이 재실 패턴에 민감함을 보임.
  - → tempio: 식당의 시간대별 손님 변동(점심/저녁 피크)에 따라 동일 규칙의 절감이 달라지므로, tempio는 영업 페이즈별로 규칙 파라미터를 분리해야 한다.
- **ASHRAE Guideline 36 Open-Source Supervisory Control Technology Development and Demonstration (CalNEXT ET22SWE0039, LBNL 협력)** (CalNEXT/California 유틸리티 신기술 실증 최종보고서 (LBNL 오픈소스 구현), 2025) — https://calnext.com/wp-content/uploads/2025/11/ET22SWE0039_ASHRAE-Guideline-36-Open-Source-Supervisory-Control-Technology-Development-and-Demonstration_Final-Report.pdf
  - G36의 존 요청(zone request)+trim & respond 리셋을 오픈소스 감독제어로 구현·실증. 핵심 시퀀스에 rogue zone 억제(특정 존의 과다 요청이 시스템 전체 리셋을 지배하지 못하게 억제)를 포함해 5개 건물급 AHU 실증에서 고정 정압 대비 팬 에너지 1.5-52.9% 절감 범위의 선행 결과를 재확인·확장.
  - → tempio: 항상 뜨거운 주방 존이 매장 전체 BOOST를 지배하지 않도록 존별 요청 가중치·억제 규칙(rogue zone suppression)을 tempio 존 센서 로직에 넣어야 한다.

### 냉방 setpoint 상향 절감 정량화 (cooling setpoint increase energy savings quantification) (8편)

- **Energy savings from temperature setpoints and deadband: Quantifying the influence of building and system properties on savings (Ghahramani, Zhang, Dutta, Yang, Becerik-Gerber)** (Applied Energy (Elsevier), 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0306261915016888
  - DOE 레퍼런스 오피스 3규모×3구조를 전 미국 기후존에서 EnergyPlus 시뮬레이션: 22.5°C 기준 대비 일일 최적 setpoint를 ±1/±2/±3°C 범위에서 고르면 평균 7.5%/12.7%/16.4% HVAC 에너지 절감.
  - → tempio: 고정 setpoint보다 '날씨에 따라 매일 setpoint를 고르는' 것만으로 두 자릿수 절감이 가능 — tempio가 외기/부하 조건으로 L/M/H를 자동 선택하는 로직의 가치를 정량 뒷받침.
- **Rethinking HVAC temperature setpoints in commercial buildings: The potential for zero-cost energy savings and comfort improvement in different climates (Papadopoulos, Kontokosta, Vlachokostas, Azar)** (Building and Environment (Elsevier), 2019) — https://www.osti.gov/biblio/1530584
  - 7개 미국 기후존 대형 오피스에서 유전 알고리즘 다목적 최적화: 점유 시간 난방 17.5°C/냉방 27°C까지 setpoint 범위를 넓히면 열쾌적 저하 없이 최대 60% HVAC 에너지 절감(zero-cost).
  - → tempio: 장비 교체 없이 setpoint 정책만으로 얻는 절감의 상한선을 보여줌 — IR 단방향이라 하드웨어 제어가 제한된 tempio가 '정책(setpoint) 최적화'에 집중하는 전략의 근거.
- **Quantifying Energy Savings from Optimal Selection of HVAC Temperature Setpoints and Setbacks across Diverse Occupancy Rates and Patterns (Talami, Dawoodjee, Ghahramani)** (Buildings (MDPI), 13(12):2998, 2023) — https://www.mdpi.com/2075-5309/13/12/2998
  - 소·중·대형 오피스 × 17개 기후존 × 4개 점유율 × 14개 점유패턴: 고정 setpoint/setback(냉방 setback 26/28°C)로 추가 11.80% 절감, 점유율·패턴별 최적 선택 시 추가 34.36–38.08% 절감 잠재량. 낮은 점유 자체로도 ~5.48% 절감.
  - → tempio: 비점유 시간대 setback(마감 후 주방 28°C 보호냉방과 동일 구조)이 두 자릿수 절감 수단임을 정량 확인 — tempio 마감 후 모드가 절감의 핵심 축이 될 수 있음.
- **Balancing Thermal Comfort and Energy Efficiency of a Public Building Through Adaptive Setpoint Temperature** (Buildings (MDPI), 15(24):4568, 2025) — https://www.mdpi.com/2075-5309/15/24/4568
  - 한국 공공건물에서 적응형(adaptive) 냉방 setpoint 전략을 시뮬레이션+현장(in situ) 평가: 전체 냉방 에너지 9.0% 절감, 냉방 지배적 월에는 월간 11.0% 이상 절감.
  - → tempio: 한국 기후·실건물에서 외기 연동 setpoint 상향이 ~9–11% 절감을 낸 가장 직접적인 국내 근거 — tempio 파일럿 절감 목표치(한 자릿수 후반~10%대)의 현실적 앵커.
- **Programmable Thermostats — Thermostat setback guidance (Energy Saver)** (U.S. Department of Energy (energy.gov), 2024) — https://www.energy.gov/energysaver/programmable-thermostats
  - 중앙 냉방 설정온도를 1도(°F) 올릴 때마다 요금 약 3% 절감, 하루 8시간 7–10°F(≈4–6°C) setback 시 연간 냉난방비 최대 10% 절감(온화한 기후일수록 절감률 큼).
  - → tempio: 고객(식당 사장)에게 제시할 수 있는 가장 보수적이고 공신력 있는 rule-of-thumb — tempio 절감 주장 하한선으로 '1°C당 약 3–6%'를 쓰는 근거.
- **Cool Biz campaign — 사무실 냉방 28°C 설정 국가 캠페인 평가** (Japan Ministry of the Environment / Federation of Electric Power Companies 평가 (Wikipedia 정리), 2005) — https://en.wikipedia.org/wiki/Cool_Biz_campaign
  - 냉방 설정 25→28°C 상향 시 Cool Biz 기간 냉방에너지 79.0 MJ/m² 절감 추정. 2005년 6–8월 전력 약 2.1억 kWh 절감(FEPC 추정), CO2 약 46만 톤 감축(환경성 추정). 참고: 도입 첫해 사무실의 32.7%만 실제로 온도를 올림.
  - → tempio: 국가 단위로도 setpoint 상향이 검증된 절감 수단이지만 '실제 적용률'이 병목 — IR 단방향이라 명령이 실제 반영됐는지 모르는 tempio는 존 센서로 적용 여부를 검증하는 루프가 필수.
- **Humidity-Aware Model Predictive Control for Residential Air Conditioning: A Field Study (Pergantis, Dhillon, Reyes Premer, Lee, Ziviani, Kircher)** (arXiv (eess.SY) preprint / Purdue 필드 실험, 2024) — https://arxiv.org/abs/2407.01707
  - 실주택 필드 실험: 습도를 모델링한 예측제어로 연간 냉방 비용 22–31%($340–497) 절감. 습도를 상수로 가정하면 에너지 절감은 비슷하지만 피크전력 제약 위반이 훨씬 빈번·심각해짐.
  - → tempio: 습도를 제어 로직에 넣는 것(tempio RH 65% soft gate)이 에너지보다 '제약 위반 방지'(불쾌 순간 방지)에 결정적이라는 필드 근거 — RH gate는 절감 기능이 아니라 컴포트 안전장치로 포지셔닝.
- **Demystifying energy savings from dynamic temperature setpoints under weather and occupancy variability** (Advances in Applied Energy (Elsevier), 2023) — https://www.sciencedirect.com/science/article/pii/S2666123323000612
  - 날씨·점유 변동성 하에서 동적 setpoint 절감을 분해 분석: 넓은 thermostat 범위 18.3–27.8°C(65–82°F) 허용 시 기후에 따라 HVAC 에너지 32–73% 절감 가능하나, 실제 절감은 날씨·점유 변동에 따라 크게 요동.
  - → tempio: 절감률은 '조건부'라는 경고 — tempio는 고정 %를 약속하지 말고 5분 틱 로그로 매장별 실측 절감(베이스라인 대비)을 산출하는 리포팅을 설계해야 함.

### deadband/히스테리시스 확대 절감 (6편)

- **Impacts of Commercial Building Controls on Energy Savings and Peak Load Reduction Potential (PNNL-25985, Fernandez et al.)** (PNNL (U.S. DOE) technical report, 2017) — https://www.pnnl.gov/main/publications/external/technical_reports/PNNL-25985.pdf
  - 34개 제어 개선 조치 중 'deadband 확대(±1°F→±3°F) + 야간 setback(65°F→60°F)'이 전국 site 에너지 절감 1위(약 7.7-7.8%): 소형 오피스 약 10%, 초등학교 최대 16% site 에너지 절감. 저노력-고절감 4대 조치 중 하나로 분류.
  - → tempio: 설비 교체 없이 제어 로직만으로 얻는 절감 중 deadband 확대가 최상위라는 국립연구소 근거로, tempio처럼 IR 단방향 규칙제어만 가능한 구조에서도 큰 절감 지렛대가 됨(영업시간 외 setback 포함).
- **The impact of increased cooling setpoint temperature during demand response events on occupant thermal comfort in commercial buildings: A review (Aghniaey & Lawrence)** (Energy and Buildings (Vol. 173, pp. 19-27), 2018) — https://www.sciencedirect.com/science/article/abs/pii/S0378778817338719
  - 냉방기 실내 작동온도를 21°C에서 25°C까지 일시 상향해도 열적 수용도(thermal acceptability)가 80% 이상 유지되고, 23.5°C에서는 90% 이상. 다만 급격한 상향은 체감 공기질·자기평가 성능 저하 보고도 있음.
  - → tempio: tempio ECO 모드에서 24°C 상단까지 드리프트를 허용해도 손님 수용도 근거가 있으며, 상향은 점진적(5분 틱 단위 완만한 드리프트)으로 해야 컴플레인 위험이 낮다.
- **Effects of dead-band and set-point settings of on/off controllers on the energy consumption and equipment switching frequency of a residential HVAC system** (Control Engineering Practice (Vol. 57), 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0959152416301238
  - 주거 HVAC on/off 제어 시뮬레이션에서 설정점 선택이 에너지 소비에 최대 49% 영향을 주고, dead-band와 설정점을 최적화하면 히트펌프(GSHP) 스위칭 빈도를 49.2% 줄임. 좁은 dead-band는 스위칭 횟수를 크게 증가시켜 기기 마모를 가속.
  - → tempio: tempio의 IR 단방향 제어는 잦은 ON/OFF 명령이 상태 불일치 위험까지 키우므로, 히스테리시스 밴드를 넓혀 5분 틱당 명령 발행 빈도를 억제하는 것이 절감과 신뢰성 모두에 유리하다.
- **Demystifying energy savings from dynamic temperature setpoints under weather and occupancy variability (Talami et al.)** (Energy and Built Environment (Vol. 5), 2024) — https://www.sciengine.com/doi/10.1016/j.enbenv.2023.07.001
  - DOE 레퍼런스 오피스 3종 × 17개 기후존 × 재실률 25-100% × setpoint 19.5-25.5°C(1°C 간격) 시뮬레이션: 저재실 시 내부 발열 감소로 2-4% 기본 절감, 외기 5-32°C 구간에서 동적 setpoint가 고정 대비 추가 2-10% 절감.
  - → tempio: tempio가 외기·재실 신호 없이 고정 밴드만 쓰면 놓치는 절감이 2-10% 수준이므로, 존 센서 기반 재실 추정이나 외기 연동을 v2 로드맵에 두되 v1 고정 밴드로도 대부분의 절감은 확보 가능하다.
- **Optimization of energy saving with adaptive setpoint temperatures by calculating the prevailing mean outdoor air temperature (Bienvenido-Huertas, Sánchez-García, Pérez-Fargallo, Rubio-Bellido)** (Building and Environment (Vol. 170, 106612), 2020) — https://www.sciencedirect.com/science/article/abs/pii/S036013231930825X
  - ASHRAE 55 적응형 쾌적 모델(prevailing mean outdoor temperature 기반)로 setpoint를 가변 운용하면 관련 연구군에서 기후 유형에 따라 10-46% 에너지 절감(스페인 3개 도시 주거 사례 포함, 남유럽 98개 도시 분석).
  - → tempio: 한국 여름 외기 이력에 따라 tempio 상단 임계(예: 무더위 지속 시 24°C 쪽 허용폭 확대)를 적응형으로 조정하는 규칙이 표준(ASHRAE 55) 기반으로 정당화된다.
- **Evaluating Thermostats' Deadbands Using HVAC Hardware-In-the-Loop Experiment for Advanced Control Strategies (Ramaraj & Sparn)** (NREL conference paper (OSTI 2998522), 2025) — https://www.osti.gov/biblio/2998522
  - 시판 서모스탯 5종을 주거용 히트펌프와 하드웨어-인-더-루프로 실측 비교: 제품마다 내장 deadband가 달라 동일 setpoint에서도 사이클링 횟수와 에너지-쾌적 트레이드오프가 상이함을 실험으로 확인.
  - → tempio: tempio가 제어하는 에어컨도 기기 자체 내장 히스테리시스가 있으므로, tempio 소프트웨어 밴드는 기기 내장 밴드보다 넓게 잡아 이중 사이클링(밴드 간섭)을 피해야 한다.

### 압축기 단주기 운전과 최소 on/off (9편)

- **Residential Equipment Part Load Curves for Use in DOE-2 (LBNL-42175)** (Lawrence Berkeley National Laboratory (LBNL) report, 1999) — https://simulationresearch.lbl.gov/dirpubs/42175.pdf
  - SEER 절차의 사이클 열화계수 Cd 기본값 0.25는 기동 시정수 76초·최대 3.125사이클/시에 해당하며, 실측 Cd는 0.10~0.2, 실제 주택 사이클률은 1.6~2.5사이클/시. 최소 압축기 ON 시간은 t_on,min=60/(4·Nmax)로, Nmax=3.125사이클/시일 때 4.8분. off-cycle 대기전력 1%(3톤 기준 약 40W)만으로도 저부하(PLR<0.2)에서 PLF가 급락한다.
  - → tempio: tempio 5분 틱은 문헌상 최소 run time 4.8분과 정합하므로, 틱마다 ON/OFF를 뒤집지 않는 최소 dwell(연속 2틱=10분) 규칙을 넣으면 시간당 3사이클 이하가 보장된다.
- **Dehumidification at Part Load (Shirey & Henderson)** (ASHRAE Journal (FSEC-GP-151-06), 2004) — https://publications.energyresearch.ucf.edu/wp-content/uploads/2018/06/FSEC-GP-151-06.pdf
  - 연속 송풍 시 압축기 가동률(runtime fraction)이 40% 미만이면 순 제습량이 0 — 코일 잔류 수분이 off-cycle에 재증발한다. 코일이 젖는 데 걸리는 시간 t_wet은 약 720초(12분), 응축수가 처음 배수되기까지 12~33분. 잠열 열화를 무시한 시뮬레이션은 실내 RH를 5~10%p 과소예측한다.
  - → tempio: tempio RH 65% soft gate가 켜졌을 때 짧은 냉방 펄스는 제습 효과가 사실상 0이므로, 습도 대응은 최소 12분 이상의 연속 압축기 가동(예: setpoint 하향 유지)으로 설계해야 하고, 마감 전 30분 송풍은 코일 수분 재증발로 RH를 되레 올릴 수 있음을 감안해야 한다.
- **The Effects of Cycling on Heat Pump Performance (Project 46640)** (EA Technology / UK DECC (Department of Energy and Climate Change) report, 2012) — https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/65695/7389-effects-cycling-heat-pump-performance.pdf
  - 실험주택 실측에서 run time 6분 미만의 단주기는 성능을 뚜렷이 저해: 2~4분 run에서 COP가 약 1.3~1.9로, 동일 외기의 장주기 운전 COP 2.1~2.9 대비 크게 하락(약 30~40%). 무손실에 가까운 이상적 최소 run time은 3.5~8.3분 사이이며, 모든 조건에서 최소 6분 run time 설계를 권고.
  - → tempio: tempio 규칙에서 냉방 ON 명령 후 최소 6분(사실상 다음 5분 틱 이후)까지는 OFF/상향 명령을 금지하는 최소 ON 홀드가 정당화된다.
- **On-off cycling losses of reversible air-to-water heat pump systems as a function of the unit power modulation capacity (Dongellini & Morini)** (Energy Conversion and Management, 2019) — https://www.sciencedirect.com/science/article/abs/pii/S0196890419306934
  - 동적 시뮬레이션 결과 단단(single-stage) on-off 기기는 시즌 내내 on-off 사이클을 반복하며 기동 과도손실로 계절성능계수(SPF)가 최대 12% 하락. 멀티스테이지·인버터 기기는 변조로 사이클 손실 대부분을 회피.
  - → tempio: tempio가 제어하는 벽걸이/스탠드 에어컨이 인버터형이라도 IR setpoint를 자주 흔들면 강제 on-off 유사 거동이 되므로, setpoint 변경 빈도 자체를 낮추는 것이 계절 효율 최대 12%를 지키는 길이다.
- **Improvements in the characterization of the efficiency degradation of water-to-water heat pumps under cyclic conditions (Fuentes, Waddicor, Salom)** (Applied Energy (vol. 179, pp. 778-789), 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0306261916309886
  - 40.5 kW 기기 실험에서 열출력은 기동 후 42~60초가 지나야 최대치에 도달하는 반면 전력소비는 20초 이내에 풀 값에 도달 — 이 불일치가 사이클 손실의 핵심. 열관성(저장수량 1.23~24.7 L/kW)에 따라 EN14825 기반 연간 COP 예측이 최대 12% 어긋나며, 대기손실은 PLR>0.2에서 무시 가능.
  - → tempio: 기동 직후 1분은 '전기만 먹고 냉방은 안 나오는' 구간이므로, tempio가 짧은 BOOST 펄스를 반복하는 패턴은 피하고 한 번 켜면 수 분 유지하는 규칙이 에너지상 유리하다.
- **Investigation on the efficiency degradation characterization of low ambient temperature air source heat pump under partial load operation** (International Journal of Refrigeration, 2022) — https://www.sciencedirect.com/science/article/abs/pii/S0140700721003960
  - 3대의 ASHP를 간헐 ON-OFF 사이클 시험한 결과 기동 손실은 2.0~17.3%, 대기 손실은 부분부하율(PLR)이 0.2에서 0.1로 떨어질 때 4.2%에서 8.9%로 급증.
  - → tempio: 저부하(과냉방 직전) 상황에서 짧게 껐다 켰다 하는 것이 가장 손실이 크므로, tempio ECO 전환 시에는 완전 OFF/짧은 재기동 반복 대신 setpoint 상향으로 부하를 낮추는 쪽이 낫다.
- **Investigation of the variability in the measurement of cyclic degradation coefficient of air conditioning systems** (Energy and Buildings, 2021) — https://www.sciencedirect.com/science/article/abs/pii/S014070072100133X
  - 동일 에어컨을 표준 요건을 만족하는 서로 다른 두 코드 테스터로 측정한 Cd가 약 20% 편차를 보임 — Cd(기본값 0.25, 통상 0.10~0.2) 자체의 측정 불확실성이 크다.
  - → tempio: tempio가 사이클 손실을 정량 가정할 때 특정 Cd 값에 과도하게 의존하지 말고 '사이클 횟수 자체를 줄인다'는 보수적 규칙(최소 on/off 시간)을 우선해야 한다.
- **Method of testing, rating and estimating the seasonal performance of central air-conditioners and heat pumps operating in the cooling season (Parken et al., 사이클 열화계수 Cd의 원전)** (NBS(現 NIST) 보고서 — SEER/AHRI 210/240 및 ASHRAE 절차의 기반, 1977)
  - 부분부하계수 PLF=1−Cd(1−PLR) 선형 모델을 정의해 Cd를 도입, 이후 DOE SEER(1979)와 ASHRAE(1983) 절차에 채택. Parken(1985)의 3개 주택 실측 냉방 사이클률은 1.6, 2.0, 2.3사이클/시로, 절차 가정치 3.125사이클/시보다 낮음.
  - → tempio: 규칙제어의 사이클 상한 목표를 '시간당 2~3사이클 이하'로 두는 것이 표준·실측 양쪽과 부합하며, tempio 5분 틱 구조에서 충분히 달성 가능하다.
- **Sizing strategy of on-off and modulating heat pump systems based on annual energy analysis (Dongellini, Naldi, Morini)** (International Journal of Refrigeration (vol. 65, pp. 183-193), 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0140700716000475
  - 이탈리아 단독주택 연간 해석에서 기기 용량 산정과 축열조 크기가 on-off 사이클 손실을 좌우하며, 이 계열 연구에서 on-off 사이클·제상 손실이 계절 효율을 5~10% 깎고, 파도바 지역 A2W 히트펌프 사례에서는 사이클 손실 페널티가 12%를 초과.
  - → tempio: 식당에 흔한 과대용량 에어컨은 낮은 PLR로 사이클 손실이 커지므로, tempio는 과대용량 존에서 히스테리시스 밴드를 넓혀 사이클 빈도를 낮추는 존별 튜닝 여지를 둬야 한다.

### 선냉(pre-cooling)/피크 이동(peak demand shifting) (8편)

- **Peak Demand Reduction from Pre-Cooling with Zone Temperature Reset in an Office Building (Xu, Haves, Piette, Braun)** (ACEEE Summer Study on Energy Efficiency in Buildings / LBNL, 2004) — https://www.aceee.org/files/proceedings/2004/data/papers/SS04_Panel3_Paper31.pdf
  - 80,000ft² 중량 구조 오피스에서 점유 시간 중 70°F(21.1°C)로 유지하다 오후 2시부터 78°F(25.6°C)로 float시키는 단순 demand-limiting 전략만으로 피크(2-5pm) 칠러 전력을 80-100%(1-2.3 W/ft²) 감축, 쾌적성 불만 없음. 선행 문헌 정리: Braun(1990) 시뮬레이션 피크부하 10-35% 감축·비용 10-50% 절감, Keeney & Braun(1997) 시카고 대형 오피스 현장에서 단순 선냉으로 피크 수요 25% 감축.
  - → tempio: tempio도 '낮은 목표 유지 → 피크 시 정책 상한(24°C)으로 완화'라는 단순 규칙만으로 피크 감축이 가능함을 보여줌 — MPC 없이 규칙 기반 v1로 충분히 효과를 낼 수 있다.
- **Demand Response with Pre-Cooling Study of a Small Commercial Building with Thermal Mass in California (Kiliccote, Yin, Piette, Nahman, Goins, Arens)** (LBNL Report 1004293 / California Energy Commission (CEC-500), 2010) — https://escholarship.org/uc/item/96z7067c
  - 산호세 소형 리테일(Cost Plus World Market) 현장 실험에서 '선냉 + 계단식 온도 리셋' 전략으로 피크 시간대 전력을 평균 최대 44%(전체 건물 전력 대비) 감축. 평상시 실내 70-72.5°F(21-22.5°C) 유지 시 고객 78%가 쾌적하다고 응답. 단, 피크 시작 시점의 수요 램프(rebound)가 피크 전 구간 감축 효과를 약화시켰고, 존 온도 설정이 1°F 단위 granularity라 지수형 리셋 구현이 제한됨.
  - → tempio: tempio와 가장 유사한 소형 상업시설·짧은 체류 고객 조건에서 44% 피크 감축이 실증됨 — 21-22.5°C 쾌적 결과는 tempio의 L=22°C 정책이 손님 쾌적성 측면에서 안전함을 뒷받침하고, IR 리모컨의 1°C 단위 계단식 리셋으로도 충분함을 시사.
- **Study on Auto-DR and pre-cooling of commercial buildings with thermal mass in California (Yin, Xu, Piette, Kiliccote)** (Energy and Buildings, 42(7), pp.967-975, 2010) — https://www.sciencedirect.com/science/article/abs/pii/S0378778810000150
  - 캘리포니아 11개 현장 실험 건물에 DRQAT 시뮬레이션 모델을 보정해 적용. 외기 최고기온 100°F(38°C) 초과일에도 선냉+DR로 피크 전력 15-30% 감축. 경량(light-mass) 건물도 냉방부하를 추운 날 35%, 더운 날 25% 감축했고, 중량 건물은 지수형 온도 리셋으로 더운 날 피크 HVAC 부하 30% 감축. 선형 리셋보다 계단식/지수형 리셋이 우수.
  - → tempio: 한국 식당처럼 축열량이 작은 경량 점포도 25-35% 수준의 피크 냉방부하 감축이 가능하며, 온도 완화는 선형이 아니라 계단식(5분 틱마다 단계 상향)으로 설계해야 함을 시사.
- **Peak load reductions: Electric load shifting with mechanical pre-cooling of residential buildings with low thermal mass (Turner, Walker, Roux)** (Energy, Vol.82, pp.1057-1067 (LBNL), 2015) — https://www.sciencedirect.com/science/article/abs/pii/S0360544215001620
  - 저축열(목조) 건물 시뮬레이션에서 기계식 선냉으로 연간 피크 냉방 전력의 50-99%를 오프피크로 이동 가능. 그러나 선냉은 항상 연간 총 냉방 전력 사용량을 증가시켰음. 대부분 기후에서 최적 조합은 '중간 길이(5시간) 선냉 창 + 얕은(23.3°C) 선냉 설정점'으로, 피크 에너지 75% 이상 이동하면서 총 에너지 페널티를 최소화. 재실자 쾌적성에는 유의한 악영향 없음.
  - → tempio: 깊고 짧은 선냉보다 '얕고 긴' 선냉(정책보다 약 1°C 낮은 23°C 수준)이 총 kWh 페널티 대비 효율적이며, 선냉은 총 전력량을 늘리므로 tempio는 이를 'kWh 절감'이 아니라 '피크 요금/개점 직후 쾌적' 목적으로 써야 함을 시사.
- **Design and Analysis of Optimal Pre-Cooling in Residential Buildings (Wang, Tang, Song)** (Energy and Buildings (Elsevier), 2020) — https://www.sciencedirect.com/science/article/pii/S0378778819335455
  - 가정용 열모델 기반 정수선형계획(ILP)으로 24시간 에너지 비용을 최소화하는 HVAC on/off 최적 선냉을 설계. 문헌의 규칙 기반 3개 전략의 일일 비용 $3.52/$1.90/$2.79 대비 최적 전략은 $1.52로 각각 56.82%/20.00%/45.52% 절감. 절감 원천은 시원한 외기 조건에서의 압축기 가동 연장과 데드밴드 제거(실내온도를 쾌적 상한 근처에 최대한 붙임).
  - → tempio: 규칙 기반 대비 모델 기반 최적화의 상방이 20-57%에 달하므로, tempio v1은 규칙으로 가되 존 센서 온도·명령 이력을 축적해 v2에서 매장별 열모델 식별(냉각/승온 시상수)로 진화할 데이터 파이프라인을 지금 설계해야 함을 시사.
- **Findings from Seven Years of Field Performance Data for Automated Demand Response in Commercial Buildings (Kiliccote, Piette, Mathieu, Parrish)** (ACEEE Summer Study / LBNL-3643E, 2010) — https://eta-publications.lbl.gov/sites/default/files/lbnl-3643e.pdf
  - 캘리포니아 250개 이상 상업·산업 시설, 60MW 이상의 OpenADR 7년 현장 데이터 종합. 상업 건물은 DR 이벤트 시 피크 수요를 5-15%, 평균 13% 감축. 선냉이 있는 사이트는 부하를 'shed'가 아니라 'shift'하며, 대부분의 자동화 사이트는 감축분을 같은 24시간 내에 되찾지 않았음.
  - → tempio: 다수 건물 평균으로는 13% 수준이 현실적 기대치이므로 tempio 파일럿 KPI를 44% 같은 최고치가 아닌 10-15% 피크 감축으로 잡는 것이 정직하며, 자동화(사람 개입 없는 규칙 실행)가 DR 성과의 반복성·신뢰성을 만든다는 점이 tempio의 자동 규칙 제어 접근을 지지.
- **Residential precooling on a high-solar grid: impacts on CO2 emissions, peak period demand, and electricity costs across California (Mayes, Zhang, Sanders)** (Environmental Research: Energy (IOP), Vol.1, No.1, 2024) — https://iopscience.iop.org/article/10.1088/2753-3751/acfa91
  - 캘리포니아(CAISO) 단독주택 시뮬레이션에서 여름철 선냉은 주택 설계에 따라 피크 시간대 전력 소비를 하루 1-4 kWh 감축하고 냉방 관련 CO2 배출을 최대 0.3 kg/day 절감. 태양광 발전이 풍부한 낮 시간으로 냉방 부하를 이동시키면 배출계수가 낮은 전력을 사용하게 되어 총 사용량이 늘어도 배출이 줄 수 있음.
  - → tempio: 선냉의 편익이 요금 구조와 그리드 전원 구성(시간대별 배출계수)에 의존함을 보여줌 — tempio의 선냉 규칙도 매장 요금제(한국 일반용 계시별 요금)의 피크 시간대 정의를 입력 파라미터로 받아야 함을 시사.
- **Demand Shifting With Thermal Mass in Large Commercial Buildings: Field Tests, Simulations and Audits (Xu, Haves, Piette, Braun)** (LBNL Technical Report (OSTI 886770) / California Energy Commission, 2006) — https://www.osti.gov/biblio/886770
  - 산타로사 연방청사 현장 실험에서 피크 전 점유 시간에 존 온도 70°F(21.1°C) 유지 후 피크(2-5pm)에 78°F(25.6°C)로 float — 피크 칠러 전력 80-100% 감축, 쾌적성 불만 없음. 병행 시뮬레이션·감사에서 상업 건물군의 선냉+shed 전략이 피크 냉방부하를 15-80% 감축 가능하나, 현장 결과는 건물별 편차가 크고(높은 감축~무감축) 방출(discharge) 전략이 나쁘면 수요 리바운드가 발생함을 확인.
  - → tempio: 감축 폭의 건물별 편차(15-80%)와 리바운드 위험은 tempio가 매장별로 감축 성과를 계측·검증하고 ECO 해제를 급격한 설정 복귀가 아닌 단계적 복귀로 설계해야 함을 시사.

### MPC vs 규칙기반(RBC) HVAC 제어 비교 — 실증 절감률, 실배포 장벽, tempio v1 설계 시사점 (9편)

- **Lessons learned from field demonstrations of model predictive control and reinforcement learning for residential and commercial HVAC: A review (Khabbazi et al.)** (Applied Energy (arXiv 2503.05022 공개판), 2025) — https://arxiv.org/abs/2503.05022
  - 2005-2025년 필드 실증 104편·206개 테스트를 리뷰. 신뢰 가능한 프로토콜(측정 기반 베이스라인, 건물 전체 제어, 7일 이상)로 필터링한 53개 테스트의 기간가중 평균 절감은 상업건물 에너지 15%/비용 13%, 주거 에너지 22%/비용 16%. 7일 미만 단기 실험은 주거 비용 절감을 57%로 과대평가(장기 실험은 22%), 건물 일부 존만 제어한 상업 실험도 27% vs 전체 건물 13%로 과대. 비용(배포/운영/유지) 보고 논문은 104편 중 13편뿐.
  - → tempio: tempio 파일럿의 절감 검증은 최소 1주 이상·측정 기반 베이스라인·식당 전체 존 기준으로 설계해야 하고, MPC 전환 기대치는 '상업 15% 수준'으로 보정해야 한다.
- **Why has advanced commercial HVAC control not yet achieved its promise? (Henze, Kircher, Braun)** (Journal of Building Performance Simulation, Vol. 18(2), pp. 217-228, 2024) — https://www.tandfonline.com/doi/full/10.1080/19401493.2024.2429728
  - MPC/RL 등 고급 제어는 통상 규칙기반 대비 비용·배출 15-25% 절감 잠재력(미국 전체로 연 $13-22B). 그러나 Siemens·JCI 등 대형 업체는 상업용 MPC를 사실상 접었고, 채택 장벽은 기술보다 배포 비용 불투명·신뢰·데이터 접근·커미셔닝 문제. 특히 LBNL 엔지니어들이 단순 '리셋 스케줄' 규칙만으로 MPC 절감 효과를 훨씬 적은 복잡도로 재현했다고 보고.
  - → tempio: 잘 설계된 규칙(리셋 스케줄류)이 MPC 이득의 대부분을 회수한다는 직접 근거 — tempio v1이 규칙제어를 고도화하는 전략의 정당화 문헌.
- **Field demonstration and implementation analysis of model predictive control in an office HVAC system (Blum et al., LBNL Building 59)** (Applied Energy, Vol. 318, 2022) — https://www.sciencedirect.com/science/article/pii/S0306261922004895
  - LBNL 캠퍼스 사무동 약 6,038 m²(3-4층)에 MPC를 실배포, 2개월 시험 기간 동안 기존 제어 대비 HVAC 에너지 약 40% 절감. 다만 온화한 캘리포니아 기후·특정 시스템 조건이며, 구현·통합 노력이 상당했다는 implementation analysis 포함.
  - → tempio: MPC 상한 사례(40%)조차 2개월·특정 기후 조건임을 보여줌 — tempio가 벤치마크로 삼을 때 기후·기간 보정이 필요.
- **Practical implementation and evaluation of model predictive control for an office building in Brussels (De Coninck & Helsen)** (Energy and Buildings, Vol. 111, 2016) — https://www.sciencedirect.com/science/article/abs/pii/S0378778815303790
  - 브뤼셀 960 m² 중소형 오피스에 MPC를 실구현, 기본 규칙기반 제어 대비 에너지 비용 30% 이상 절감을 실측으로 보고. 소규모 건물에서도 MPC가 작동함을 보였으나 모델링·통합 작업이 필요했음.
  - → tempio: 식당급 소규모 건물에서도 MPC가 30%+ 비용 절감을 낸 사례 — 단, 양방향 액추에이션과 상태 피드백이 전제라 IR 단방향 tempio에는 직접 이식 불가.
- **Experimental analysis of model predictive control for an energy efficient building heating system (Široký, Oldewurtel, Cigler, Prívara)** (Applied Energy, Vol. 88(9), pp. 3079-3087, 2011) — https://www.sciencedirect.com/science/article/abs/pii/S0306261911001668
  - 프라하 실건물(체코공대 건물) 난방 시스템에서 2개월 실험으로 기상 예보 기반 MPC를 검증, 단열 수준·외기온에 따라 기존 제어 대비 15-28% 에너지 절감. 초기 대표 필드 실증 중 하나.
  - → tempio: MPC 이득의 상당 부분이 '기상 예측 + 건물 열질량 선활용'에서 나옴 — tempio도 외기온 예보 기반 프리쿨/ECO 전환 규칙으로 이 이득의 일부를 규칙제어에 흡수 가능.
- **Model Predictive Climate Control of a Swiss Office Building: Implementation, Results, and Cost-Benefit Analysis (Sturzenegger et al., OptiControl-II)** (IEEE Transactions on Control Systems Technology, Vol. 24(1), 2016) — https://www.researchgate.net/publication/277623361_Model_Predictive_Climate_Control_of_a_Swiss_Office_Building_Implementation_Results_and_Cost-Benefit_Analysis
  - 완전 재실 상태 스위스 오피스 건물을 7개월간 MPC로 실운전 — 안정 운영과 양호한 쾌적을 달성했고, 시뮬레이션 비교에서 기존 산업표준 규칙제어 대비 유의한 에너지·쾌적 개선(프로젝트 시뮬레이션 기준 약 20% 제어 에너지 절감 잠재)을 시사. 동시에 유사 건물군에 대한 비용-편익 분석을 수행해 MPC 도입 비용(모델링·엔지니어링)이 주요 걸림돌임을 정량화.
  - → tempio: 장기(7개월) 실운전에서도 MPC 도입의 경제성은 모델링·엔지니어링 비용이 좌우 — 상태 피드백 없는 tempio 환경에서는 이 비용이 더 커지므로 v1 규칙제어 선택이 합리적.
- **Economic model predictive control for building HVAC system: A comparative analysis of model-based and data-driven approaches using the BOPTEST Framework** (Applied Energy, Vol. 374, 2024) — https://ideas.repec.org/a/eee/appene/v374y2024ics0306261924013527.html
  - 표준화 벤치마크(BOPTEST)에서 모델기반·데이터기반 경제 MPC를 규칙기반 베이스라인과 비교 — 두 MPC 모두 RBC 대비 불쾌적(discomfort) 30-95% 감소, 에너지 비용 17-34% 절감. MPC 이득의 큰 몫이 '절감'만이 아니라 '쾌적 위반 감소'에서 나옴.
  - → tempio: tempio 평가 KPI에 kWh만이 아니라 쾌적 지표(22-24°C 밴드 체류율, RH 65% 초과 시간)를 반드시 병행해야 공정한 비교가 된다.
- **Energy performance evaluation of the ASHRAE Guideline 36 control and reinforcement learning-based control using field measurements** (Energy and Buildings, 2024) — https://www.sciencedirect.com/science/article/abs/pii/S0378778824011216
  - 실측 필드 데이터 기반 평가에서 ASHRAE Guideline 36(고성능 '규칙기반' 시퀀스) 제어가 베이스라인 대비 시간평균 HVAC 에너지 45% 절감, 보정된 연간 모델 기준 42% 절감. 고급 학습형 제어와 견줄 만한 수준을 표준화된 규칙만으로 달성.
  - → tempio: 표준화된 고성능 규칙 시퀀스(리셋·스케줄·최소풍량 최적화)가 학습/예측 제어급 절감을 낸다는 실측 근거 — tempio HOLD/BOOST/ECO 규칙을 G36식 리셋 로직으로 다듬는 방향 지지.
- **Energy Saving Estimation of ASHRAE Guideline 36 Supervisory Setpoint Reset Controls / Simulation-based Assessment of ASHRAE Guideline 36 (PNNL 연구 시리즈)** (PNNL report / conference·journal publications, 2023) — https://www.pnnl.gov/publications/energy-saving-estimation-ashrae-guideline-36-supervisory-setpoint-reset-controls
  - PNNL 시뮬레이션 평가에서 중형 상업건물에 Guideline 36 시퀀스 적용 시 HVAC 에너지 평균 약 31% 절감(난방기 최대 41%), 캘리포니아 필드 실증은 건물 전체 전력 11-35% 절감. 절감의 핵심 동인은 setpoint 리셋, 최소풍량 축소, 재실 기반 스케줄링.
  - → tempio: 규칙제어 절감의 핵심 동인이 'setpoint 리셋 + 재실 기반 스케줄'임을 정량화 — tempio의 정책 L/M/H 온도 리셋과 영업시간/마감 스케줄 규칙이 바로 이 레버에 해당.

### 식당·소상공 HVAC 특성 (restaurant & small commercial HVAC characteristics) (8편)

- **Food service buildings are highly energy intensive (2018 CBECS 분석)** (U.S. Energy Information Administration (EIA), Today in Energy / CBECS 2018, 2023) — https://www.eia.gov/todayinenergy/detail.php?id=60241
  - 식음료 건물의 에너지 집약도는 263 kBtu/ft²로 상업건물 평균 70 kBtu/ft²의 약 3.8배이며, 평균 면적은 4,800 ft²로 소형(평균 16,300 ft²)이다. 최종용도 비중은 조리 40%, 냉장 15%, 난방 12%이고, 냉방 에너지 집약도(약 19 kBtu/ft²)는 상업건물 유형 중 최고 수준이다.
  - → tempio: tempio가 다루는 식당은 냉방 집약도가 상업건물 중 최상위라 에어컨 규칙제어의 절감 여지가 크고, 조리 내부발열이 지배적이라 존센서 기반 실측이 외기예측보다 중요하다.
- **Technical Support Document: 50% Energy Savings for Quick-Service Restaurants (PNNL-19809)** (Pacific Northwest National Laboratory (PNNL) technical report, 2010) — https://www.osti.gov/biblio/990132
  - ASHRAE 90.1-2004 기준 대비 퀵서비스 식당에서 전건물 50% 에너지 절감이 단순회수기간 5년 이하의 효율화 패키지(고효율 HVAC, 주방환기 제어, 조명 등)로 달성 가능함을 시뮬레이션으로 입증했다.
  - → tempio: 소형 식당은 설비교체 없이도 제어·운영 개선만으로 큰 절감 폭이 남아 있는 건물 유형이라는 근거로, IR 리모컨 수준의 후장착(retrofit) 제어라는 tempio 접근을 정당화한다.
- **Advanced Rooftop Control (ARC) Retrofit: Field-Test Results (PNNL-22656)** (Pacific Northwest National Laboratory (PNNL) technical report (Wang & Katipamula), 2013) — https://www.osti.gov/biblio/1096129/
  - 4개 주 8개 상업건물의 옥상형 유닛(RTU) 66대에 후장착 고급제어를 적용한 실측에서 HVAC 에너지가 평균 57% 절감됐고, 개별 유닛 절감률은 20~90%로 편차가 컸다. 팬 상시운전 시간이 긴 건물일수록 절감이 컸다.
  - → tempio: 후장착 제어의 실측 절감이 크지만 건물별 편차가 20~90%로 극심하므로, tempio도 매장별 파일럿 실측(before/after)으로 절감률을 개별 검증해야 한다.
- **Electricity use in the commercial kitchen** (International Journal of Low-Carbon Technologies (Oxford, peer-reviewed; Mudie, Essah, Grandison, Felgate), 2016) — https://academic.oup.com/ijlct/article/11/1/66/2363520
  - 영국 14개 가스트로펍 실측에서 주방 전력이 일평균 294.4 kWh로 매장 전체 전력의 약 63%를 차지했다. 냉장이 주방 소비의 41%, 조리기기가 59%였고, 식사 1끼당 전력은 1.52~3.32 kWh로 최대 2배 이상 매장 간 편차가 있었으며 운영자 행동으로 최대 70% 수준의 절감 여지가 보고됐다.
  - → tempio: 주방 기기 발열·전력이 매장 부하의 절반 이상을 좌우하므로, tempio의 마감 후 주방 28/25°C 보호냉방과 주방/홀 존 분리 센싱이 타당하다는 실측 근거가 된다.
- **Evaluation of cooling setpoint setback savings in commercial buildings using electricity and exterior temperature time series data** (Energy (Elsevier, peer-reviewed; OSTI 1977093), 2021) — https://www.osti.gov/biblio/1977093
  - 상업건물 432동의 전력·외기온 시계열 실측 데이터 분석에서 냉방철 설정온도 1°C 완화(setback)는 건물 연간 총 전력소비의 평균 약 1.1% 절감에 해당했다 — 시뮬레이션 기반 냉방에너지 % 수치보다 훨씬 보수적인 실측치.
  - → tempio: tempio가 절감 효과를 사용자에게 보고할 때 '냉방 에너지 %'와 '매장 총 전기요금 %'를 구분해야 하며, 총액 기준 기대치는 1°C당 약 1% 수준으로 보수적으로 잡아야 한다.
- **Energy savings of commercial kitchen ventilation and air conditioning systems based on cooking oil control and thermal comfort (Zhang, Yang, Gao et al.)** (Energy and Buildings, 2024) — https://www.sciencedirect.com/science/article/abs/pii/S037877882400433X
  - 상업주방에서 조리시점 수요기반(on-demand) 환기는 환기+냉방 에너지를 71.16% 절감했고, 배기풍량 최적화(풍량 20% 감축)는 50.81% 절감했다. 여름철에는 보충급기(make-up air) 중 30%만 22°C로 컨디셔닝하는 것이 쾌적·오염제어를 만족하며 최적이었다.
  - → tempio: 주방 냉방 부하는 조리 스케줄에 강하게 종속되므로, tempio의 5분 틱 규칙에 영업시간/조리 피크 시간대 프로파일을 반영하면(예: 피크 전 선행 BOOST) 절감·쾌적 양쪽에 유리하다.
- **Guidance on Demand-Controlled Kitchen Ventilation** (U.S. DOE EERE / Better Buildings Alliance (OSTI 1755519), 2015) — https://www.osti.gov/biblio/1755519
  - 상업 식음료시설의 수요제어 주방환기(DCKV) 시스템 구성과 적용 조건을 정리한 DOE 공식 지침으로, 조리 강도가 후드 설계 최대치보다 낮은 시간대에만 배기량을 낮춰 절감이 발생하며 조리기기가 항상 동시·최대로 쓰이지 않는 식당 운영 특성이 절감의 전제임을 명시한다.
  - → tempio: 식당 부하는 '설계 최대'가 아니라 시간대별 조리 강도를 따라 출렁인다는 공식 근거로, tempio가 고정 설정온도가 아닌 시간대·점유 기반 HOLD/BOOST/ECO 상태 전환을 쓰는 설계와 부합한다.
- **Restaurant Energy Use Benchmarking Guideline (NREL/SR-5500-50547; Hedrick, Smith, Field)** (National Renewable Energy Laboratory (NREL) technical report, 2011) — https://docs.nrel.gov/docs/fy11osti/50547.pdf
  - 식당은 단위면적당 에너지소비가 상업건물 중 최상위권임을 전제로, 면적(ft²)뿐 아니라 제공 식수(meals served)·영업시간으로 정규화한 식당 전용 벤치마킹 지표와 절차를 2011년에 표준화했다.
  - → tempio: tempio의 매장 간 절감 성과 비교는 면적 기준이 아니라 영업시간·좌석/식수 기준 정규화가 필요하다는 방법론적 근거.

### 스케줄/재실 기반 기동정지 (occupancy/schedule-based HVAC start-stop, optimal start/stop) (6편)

- **Implementation and validation of optimal start control strategy for air conditioners and heat pumps** (Applied Thermal Engineering (Vol. 257, Part A; Kim, Yu, Lutes, Katipamula — PNNL), 2024) — https://www.sciencedirect.com/science/article/abs/pii/S1359431124019240
  - 실건물 2곳에서 4가지 데이터 기반 optimal start 모델을 검증, 유닛당 하루 2-5 kWh 절감. 기존 관행은 재실 60-120분 전 고정 기동으로 과잉 운전이며, 주말 셋백 후 월요일에는 모델이 기동 리드타임을 과소 추정하는 경향 확인.
  - → tempio: tempio도 개점 전 고정 리드타임 대신 존센서 온도로 회복시간을 학습하는 adaptive start가 가능하며, 휴무 다음날(월요일 효과)은 리드타임을 보수적으로 늘려야 함.
- **Impacts of Commercial Building Controls on Energy Savings and Peak Load Reduction (PNNL-25985)** (PNNL report (Fernandez et al., US DOE), 2017) — https://www.pnnl.gov/main/publications/external/technical_reports/PNNL-25985.pdf
  - 미국 상업건물 전체 시뮬레이션에서 개별 제어 조치별 국가 평균 절감: 온도조절기 설정/스케줄 6.5%, optimal start 5.9%, 급기온도 리셋 2.5% 등 — 스케줄·셋포인트 관련 조치가 단일 조치 중 최상위권.
  - → tempio: 복잡한 알고리즘 이전에 '영업시간 스케줄 + 셋포인트 준수'만 규칙으로 강제해도 한 자릿수 중반 % 절감이 문헌적으로 뒷받침됨 — tempio v1의 스케줄 기반 기동정지가 가장 검증된 첫 수확.
- **Nationwide HVAC energy-saving potential quantification for office buildings with occupant-centric controls in various climates** (Applied Energy (Vol. 279, 115727; Pang, Chen, Zhang, O'Neill, Cheng, Dong), 2020) — https://www.sciencedirect.com/science/article/abs/pii/S0306261920312186
  - 2개 건물유형 × 3개 재실센싱 시나리오 × 16개 미국 기후존 시뮬레이션에서 재실 기반 제어(OCC)가 HVAC 에너지를 상황별 19-45% 절감.
  - → tempio: 존센서 재실 신호를 셋포인트 완화/기동정지에 연결하면 정적 스케줄 대비 두 자릿수 % 추가 절감 여지가 있음 — tempio 존센서의 가치 근거.
- **Long-term field testing of the accuracy and HVAC energy savings potential of occupancy presence sensors in a single-family home** (Energy and Buildings (Pang, Guo, O'Neill, Dong et al.), 2024) — https://www.osti.gov/biblio/2479675
  - 20개월 필드 테스트: 2023 냉방시즌 재실기반 제어로 1,958 kWh(17.6%) 절감, 최적 조건에서 일 최대 35%. 그러나 재실센서 전체 정확도 83.8%, 미탐지율(FNR) 47.4%, 취침 중 정지 재실자에 대해 FNR 거의 100%로 쾌적 침해 발생.
  - → tempio: 재실센서 미탐지(가만히 앉은 손님)가 냉방 꺼짐 → 컴플레인으로 직결되므로, tempio는 재실 신호를 즉시 정지가 아닌 지연·소프트 게이트(예: ECO 전환)로만 써야 함.
- **Quantification of HVAC energy savings through occupancy presence sensors in an apartment setting: Field testing and inverse modeling approach** (Energy and Buildings, 2023) — https://www.sciencedirect.com/science/article/abs/pii/S0378778823009829
  - 아파트 필드 테스트 + 역모델링으로 재실센서 기반 제어가 시험기간 냉방 에너지 약 15.1%(약 109 kWh) 절감.
  - → tempio: 냉방 전용(COOL-only) 환경에서도 재실 기반 셋포인트 완화로 15% 수준 절감이 실측으로 확인됨 — tempio 파일럿 절감 목표치 산정에 참조 가능.
- **Quantifying Energy Savings from Optimal Selection of HVAC Temperature Setpoints and Setbacks across Diverse Occupancy Rates and Patterns** (Buildings (MDPI, 13(12):2998), 2023) — https://www.mdpi.com/2075-5309/13/12/2998
  - 다양한 재실률·재실 패턴에 대해 셋포인트/셋백 최적 선택을 시뮬레이션: 부하가 낮은 시간대에 비재실 셋백을 배치하고 고부하 시간대에 최적 셋포인트를 적용한 패턴에서 재실률 평균 48.82% 절감 — 절감량이 재실 '패턴'에 크게 좌우됨.
  - → tempio: 식당의 브레이크타임(아이들 시간대)을 셋백 구간으로 명시적으로 모델링하면 동일 셋포인트라도 절감이 크게 달라짐 — tempio 스케줄에 브레이크타임 개념 도입 근거.

### 송풍 모드와 증발기 수분 재증발 (fan-only / continuous fan 운전 시 증발기 코일 응축수 재증발과 실내 습도 영향) (7편)

- **Another Aspect of Duty Cycling: Effects on Indoor Humidity (Khattar, Swami, Ramanan)** (ASHRAE Transactions (FSEC-PF-118-87, Florida Solar Energy Center), 1987) — https://publications.energyresearch.ucf.edu//wp-content/uploads/2018/06/FSEC-PF-118-87.pdf
  - 실측(플로리다 2개 건물): 압축기 10분 on/10분 off 사이클에서 응축된 수분의 19%가 fan-on(연속 송풍) 중 실내로 재증발했고, 압축기 5분만 도는 10분 사이클에서는 습기 제거율이 fan-auto 대비 44% 감소. 압축기 가동률 ~25%에서 fan-on의 습기 제거율은 fan-auto의 1/2.5 이하(60%+ 저하)였고 실내 RH가 55%에서 65%로 상승. 압축기 재기동 후 응축 시작까지 fan-on은 5분+, fan-auto는 ~2분 지연.
  - → tempio: 마감 전 30분 송풍은 코일 잔류 응축수를 실내로 되돌려 RH를 최대 ~10%p 올릴 수 있으므로, tempio 송풍 단계는 RH 65% soft gate와 반드시 연동해야 한다.
- **A Model to Predict the Latent Capacity of Air Conditioners and Heat Pumps at Part-Load Conditions with Constant Fan Operation (Henderson, Rengarajan)** (ASHRAE Transactions 102(1): 266-274, 1996) — https://www.osti.gov/biblio/392453
  - 연속 송풍+압축기 사이클링 시 잠열(제습) 용량 저하를 runtime fraction의 함수로 예측하는 최초의 공학 모델. 파라미터: t_wet(코일 수분 보유량/정상 잠열용량, 현장값 720초=12분), γ(초기 재증발률/정상 잠열용량, 현장값 1.07), 기동 시정수 τ≈75초, 최대 사이클률 N_max≈3 cycles/h.
  - → tempio: 코일 수분의 시간 규모(t_wet ~12분)는 tempio 5분 틱 2-3개에 해당하므로, COOL→FAN 전환 직후 2-3틱의 RH 상승은 정상 물리현상으로 취급해 게이트 오탐을 막아야 한다.
- **The Impact of Part-Load Air-Conditioner Operation on Dehumidification Performance: Validating a Latent Capacity Degradation Model (Henderson)** (ASHRAE IAQ & Energy '98 Conference, 1998)
  - 현장 실측(수열원 히트펌프, 연속 송풍): 정상상태 SHR 0.76이던 시스템이 압축기 runtime fraction 40% 미만에서는 잠열(습기) 제거가 0이 됨 — 부분부하에서 제습 능력이 완전히 사라짐을 실증. 모델 파라미터 t_wet=720초, γ=1.07로 실측과 일치.
  - → tempio: 압축기 가동률이 낮은 ECO/HOLD 구간에서 실내기 팬이 계속 돌면 제습이 사실상 0이므로, tempio는 저부하 시 FAN 유지 대신 OFF를 선택하는 편이 습도 관리에 유리하다.
- **Residential Equipment Part Load Curves for Use in DOE-2 (Henderson, Huang, Parker)** (LBNL report LBNL-42175, 1999) — https://simulationresearch.lbl.gov/dirpubs/42175.pdf
  - 사이클링 냉방기의 부분부하 효율 저하를 정량화: SEER 절차의 기본 열화계수 Cd=0.25는 기동 시정수 τ=76초, 최대 사이클률 3.125 cycles/h에 대응하며, 현대 장비 실측 Cd는 0.10-0.2(시정수 40-60초). 부분부하비(PLR)가 낮을수록 효율·잠열 성능이 급락.
  - → tempio: 짧은 on/off 토글은 효율 10-25%를 깎으므로 tempio 히스테리시스는 5분 틱마다 상태를 뒤집지 말고 최소 on-time(예: 2-3틱)을 보장해야 한다.
- **Understanding the Dehumidification Performance of Air-Conditioning Equipment at Part-Load Conditions (Shirey, Henderson, Raustad)** (U.S. DOE final report (FSEC-CR-1537-05), DOI 10.2172/881342, 2006) — https://www.osti.gov/biblio/881342
  - 코일 8종 실험실 시험 + 현장 7개소 실측으로 잠열 열화 모델을 확장·검증한 DOE 최종보고서. 연속 송풍+단단 압축기 조합에서 부분부하 잠열 제거가 정격의 50% 미만으로 떨어질 수 있음을 확인했고, off-cycle 재증발의 이론적 처리와 다양한 팬 제어 전략을 반영해 EnergyPlus용 시간단위 모델로 정리.
  - → tempio: 이 검증된 모델(t_wet, γ 기반)은 tempio가 상태 피드백 없이도 '압축기 off 후 몇 분간 RH가 얼마나 오를지'를 규칙으로 근사하는 데 쓸 수 있는 표준 레퍼런스다.
- **Dehumidification Issues of Standard 62-1989 (Kosar, Witte, Shirey, Hedrick)** (ASHRAE Journal 40(3), 1998)
  - 잠열 열화(재증발)를 무시하는 시간단위 건물 시뮬레이션은 소형 사무실 조건에서 실내 습도를 5-10%p RH 낮게(과소) 예측함 — 즉 실제 실내 RH는 단순 모델 예상보다 5-10%p 높다.
  - → tempio: tempio가 단순 냉방 능력 가정으로 습도를 추정하면 실제보다 5-10%p 낙관하게 되므로, RH 65% 게이트에는 존 센서 실측 RH만 사용해야 한다.
- **Adaptable Cooling Coil Performance During Part Loads in the Tropics — A Computational Evaluation** (Energy and Buildings 159: 148-163, 2018) — https://escholarship.org/uc/item/176977qw
  - 열대(고습) 기후 시뮬레이션: 과대 사이징된 코일은 부분부하에서 SHR이 올라가 제습·IAQ가 악화되며, 100% 과대 코일에서 활성 열수(rows)를 부하에 맞춰 줄이는 적응형 코일이 설계부하의 25%까지 에너지 페널티 없이 습도 제어를 개선. 부분부하+연속 팬에서 압축기 정지 시 증발기 온도 상승으로 코일 표면 수분 재증발이 증가해 존 습도가 상승함을 확인.
  - → tempio: 한국 여름 식당처럼 고습·과대사이징이 흔한 환경에서는 부분부하 시간이 길수록 습도가 밀려 올라가므로, tempio의 22-24°C 정책은 습도가 높을 때 사이클링을 줄이는(연속 저부하 냉방 유지) 방향이 유리하다.

### 서모스탯/센서 위치 편향 (thermostat/sensor placement bias) (10편)

- **Differences in temperature measurement by commercial room temperature sensors: Effects of room cooling system, loads, sensor type and position (Shinoda, Mylonas, Kazanci, Tanabe, Olesen)** (Energy and Buildings (vol. 231, 110630), 2021) — https://doi.org/10.1016/j.enbuild.2020.110630
  - 기후챔버 2인 오피스 셋업에서 무선 9종+유선 2종 센서를 기준 공기/글로브 온도계와 비교: 같은 위치에 둔 센서들끼리도 최대 1.8K 측정 차이가 났고, 센서가 '공기온도를 재는지 글로브(복사 포함) 온도를 재는지'에 대한 가정이 편차의 가장 큰 요인이었다. 냉방부하 33 vs 61 W/m2, 전공기 vs 복사+환기 시스템에 따라 편차가 달라졌고, 고부하에서는 복사시스템 쪽 편차가 더 작았다.
  - → tempio: tempio 존센서도 기기·장착 위치 자체로 ~1-2°C급 편차를 가질 수 있으므로 설치 시 기준온도계 대비 캘리브레이션(오프셋 저장)과 복사열원(주방, 창, 조리기구) 회피 배치가 필수다.
- **Investigating thermostat sensor offset impacts on operating performance and thermal comfort of three different HVAC systems in Wuhan, China (Li, Yao, Hu, Fang, Wang)** (Case Studies in Thermal Engineering (vol. 31, 101788), 2022) — https://doi.org/10.1016/j.csite.2022.101788
  - 우한 오피스 건물을 EnergyPlus로 GSHP/VRF/칠러+보일러 3개 시스템에 대해 동일 조건 시뮬레이션하고 서모스탯 오프셋 결함을 -5~+5°C 범위, 1°C 간격으로 주입해 에너지·운전성능·PMV 쾌적을 정량 비교했다. 오프셋의 크기와 방향(+/-)에 따라 세 시스템의 영향이 서로 달랐고, GSHP가 가장 둔감했다.
  - → tempio: 1°C 단위의 센서 오프셋만으로도 에너지/쾌적 결과가 시스템별로 유의하게 갈리므로, tempio의 22-24°C 1°C 간격 정책에서는 존센서 오프셋 검증(±1°C 이내 보장)이 히스테리시스 임계값 설계보다 선행돼야 한다.
- **Temperature Sensing Optimization for Home Thermostat Retrofit** (Sensors (MDPI), 21(11):3685, 2021) — https://pmc.ncbi.nlm.nih.gov/articles/PMC8198709/
  - 주택 실측+시뮬레이션에서 주방에 있던 서모스탯은 최적 기준온도 대비 1.5±0.4°C 편차, 최적 위치(침실2)는 0.6±0.3°C 편차였다. 센서를 최적 위치로 옮기고 21°C 설정으로 바꾸면 베이스라인 대비 약 7% 절감(구성에 따라 7.1-23.3% 범위), 쾌적 위반율 POR ≤ 4%, 회수기간은 2.5 난방시즌 미만(스마트 알고리즘 포함 시 1년 미만).
  - → tempio: 조리 열원이 있는 식당에서 '주방 근처 센서 = 약 1.5°C 상시 편향'이라는 직접적 근거로, tempio 존센서는 주방 열기류 밖 손님 좌석 높이에 두고 주방존은 별도 정책(28/25°C)으로 분리한 현 설계를 지지한다.
- **ANSI/ASHRAE Standard 55-2023: Thermal Environmental Conditions for Human Occupancy (수직 온도차 국소 불쾌적 기준)** (ASHRAE Standard, 2023) — https://blog.ansi.org/ansi/ansi-ashrae-55-2023-thermal-environmental-conditions/
  - 발목(0.1m)-머리(착석 1.1m/기립 1.7m) 수직 공기온도차 허용 한계를 착석 3°C, 기립 4°C로 규정하며, 2023판은 수직 온도구배에 대한 예상불만족률(PPD∆T) 기반 평가 방법을 신설했다. 후속 연구는 중립 열감각에서는 5°C/m까지 허용 가능함을 보고했다.
  - → tempio: 천장 카세트 냉방 공간에서 사람 높이(1.1m급) 존센서 측정이 재실자 체감의 표준 기준점이며, 천장부 리턴에어 온도와 3°C 이상 벌어질 수 있음을 규범적으로 뒷받침한다.
- **Ductless Mini-Split Heat Pump Comfort Evaluation (Fraunhofer CSE, NREL technical monitor)** (NREL Technical Report NREL/SR-5500-56710 (DOE Building America), 2013) — https://docs.nrel.gov/docs/fy13osti/56710.pdf
  - 텍사스 오스틴 주택 2채에서 중앙공조(CAC)→덕트리스 미니스플릿(DMSHP) 개조 전후 4개 방의 온습도를 15분 간격 실측: 외기 85°F(29.4°C) 이상인 날 방간 최대 평균 온도차가 약 3°F(1.7°C)였고, CAC는 거실의 단일 서모스탯 위치 탓에 타 방 편차가 발생했다. DMSHP 운전 시 RH가 높게 유지돼 ASHRAE 쾌적존을 벗어났고, 재실자는 제습모드 대신 온도를 낮춰(과냉방) RH를 잡으려 했다.
  - → tempio: IR 단방향 제어 대상인 스플릿형 에어컨은 제습을 스스로 잘 못 해 사용자가 과냉방으로 대응한다는 실측 근거로, tempio의 RH 65% soft gate와 '온도 하향 대신 제습성 운전' 로직의 타당성을 지지한다.
- **Temperature Stratification and Air Change Effectiveness in a High Cooling Load Office with Two Heat Source Heights in a Combined Chilled Ceiling and Displacement Ventilation System (Schiavon, Bauman, Tully, Rimmer)** (ASHRAE 학회 논문 (UC Berkeley CBE / Price Industries 실험실 연구), 2012) — https://parc-ceilings.com/wp-content/uploads/2021/04/temp-stratification-and-air-change-effectiveness-in-a-high-cooling-load.pdf
  - 91 W/m2 고냉방부하 오피스 챔버 실험에서 재실역(occupied zone) 수직 성층은 중앙값 최대 2.95°C, 열원(전체 열취득의 51%)을 바닥에서 1.5m 높이로 올리면 성층이 0.8°C 증가했다. 천장 복사패널 온도가 1°C 내려갈 때마다 성층은 0.13°C 감소했고, 패널 표면 18°C 이상이면 머리-발목 온도차 최소 1.5°C가 유지됐다.
  - → tempio: 냉방 중에도 사람 높이 기준 1.5-3°C의 수직 성층이 실존하므로 천장(카세트 흡입구) 온도는 좌석 높이보다 계통적으로 높게 읽힌다 — 존센서 값과 에어컨 내부 센서 기반 동작이 다를 것을 전제로 히스테리시스를 설계해야 한다.
- **Evaluation of thermostat location for multizone commercial building performance (ORNL)** (Journal of Building Engineering (vol. 70, 106212), 2023) — https://doi.org/10.1016/j.jobe.2023.106212
  - 멀티존 상업건물 모델링으로 서모스탯 위치 시나리오 2종을 비교: 창 방위·크기, 재실, 공간용도가 다른 존들을 하나의 센서 위치로 대표시키면 베이스라인 대비 냉방 미충족 시간(unmet hours)이 최대 750시간, 난방은 최대 50시간까지 벌어졌다.
  - → tempio: 홀·주방·창가처럼 부하 특성이 다른 구역을 한 존센서로 묶으면 냉방 쪽에서 특히 큰 미충족이 생기므로, tempio는 에어컨 실내기 단위로 존을 나누고 존별 센서-정책 매핑을 유지해야 한다.
- **HVAC energy savings, thermal comfort and air quality for occupant-centric control through a side-by-side experimental study (Kong, Dong, Zhang, O'Neill)** (Applied Energy (vol. 306, 117987), 2022) — https://www.sciencedirect.com/science/article/pii/S0306261921012903
  - 실제 오피스 두 방을 동시(side-by-side) 비교: 스케줄 기반 베이스라인 대비 재실 센서 기반 제어(OBC)가 코일 부하 13.4%, 외기 부하 28.9% 절감을 달성했다. 재실 감지 센서 자체의 오차도 정량화해 플로어매트 센서는 47.2% 불일치율(허용오차 5인 기준 정확도 84.4%)을 보였다.
  - → tempio: 센서 기반 제어의 절감은 센서 신뢰도에 종속된다는 실증으로, tempio도 존센서 데이터 품질 게이트(예: 10분 stale 컷)를 제어 판단 앞단에 두는 방향이 옳다.
- **Ceiling-fan-integrated air-conditioning: thermal comfort evaluations** (Buildings & Cities (peer-reviewed journal), 2021) — https://journal-buildingscities.org/articles/10.5334/bc.137
  - 냉방 공간에서 실링팬 병용 시 1.1m 높이 실내 수평 온도차가 팬 중앙 배치 시 0.2°C 이내, 코너 배치 시 0.4°C 이내로 줄었고, 재실역 온도 불균일이 26-43% 감소했다.
  - → tempio: 강한 기류 혼합(팬/BOOST/송풍)은 존센서 1점 측정의 대표성을 크게 올리므로, tempio는 성층이 의심될 때(존센서-정책 괴리 지속) BOOST나 송풍으로 먼저 혼합한 뒤 온도를 판정하는 순서가 유효하다.
- **Impacts of HVACR temperature sensor offsets on building energy performance and occupant thermal comfort (Yoon, Yu, Wang, Wang)** (Building Simulation (Springer), 12(2):259-271, 2019) — https://link.springer.com/article/10.1007/s12273-018-0475-3
  - 건물 에너지 시뮬레이션으로 HVACR 내 온도센서 오차를 단독/복합 케이스로 주입해 에너지 소비 변화, 시스템 운전성능, '오차 위치·크기별 재실자 미충족 설정점 시간'을 특성화했다. 공개 초록에는 케이스별 %수치가 제시되지 않으나, 오차 위치(수요측 vs 공급측)에 따라 영향 크기가 다름을 보였다.
  - → tempio: 센서 오차의 '위치'가 결과를 좌우한다는 프레임으로, tempio에서는 제어 판단에 쓰는 온도가 (천장 리턴에어가 아닌) 수요측=재실자 높이 존센서여야 한다는 선택을 정당화한다.

### IR 원격 레트로핏 제어 (split/room AC 스마트 컨트롤러 레트로핏, 단방향 IR 제어의 효과와 한계) (8편)

- **Reducing Transient and Steady State Electricity Consumption in HVAC Using Learning-Based Model-Predictive Control (BRITE testbed)** (Proceedings of the IEEE, Vol. 100, No. 1 (UC Berkeley), 2012) — https://www.researchgate.net/publication/220473428_Reducing_Transient_and_Steady_State_Electricity_Consumption_in_HVAC_Using_Learning-Based_Model-Predictive_Control
  - 가정용 룸 에어컨을 레트로핏한 BRITE 테스트베드에서 학습기반 MPC가 기존 two-position(단순 on/off 히스테리시스) 제어 대비 30–70% 에너지 절감을 달성했다 — 더운 날 약 30%, 서늘한 날 최대 70%, 쾌적 온도는 유지.
  - → tempio: tempio v1의 HOLD/BOOST/ECO 히스테리시스는 바로 이 'two-position' 베이스라인에 해당하므로, 존 센서 온도 기울기로 단순 열모델을 학습해 선제 on/off 타이밍을 잡는 것만으로도 큰 개선 여지가 있다.
- **HVAC energy savings, thermal comfort and air quality for occupant-centric control through a side-by-side experimental study** (Applied Energy, Vol. 306, 2022) — https://www.sciencedirect.com/science/article/pii/S0306261921012903
  - 동일 조건 side-by-side 실험에서 재실(occupancy) 기반 HVAC 제어가 주간 에너지 17–24% 절감을 달성했고, 열쾌적·체감 공기질 모두 80% 만족 기준을 상회했다.
  - → tempio: 존 센서에 재실 신호(또는 영업시간 스케줄)를 결합한 setback이 tempio 5분 틱 규칙에서 가장 검증된 절감 수단이며, 쾌적 저하 없이 가능함을 뒷받침한다.
- **Evaluation of the Space Heating and Cooling Energy Savings of Smart Thermostats in a Hot-Humid Climate using Long-term Data** (ACEEE Summer Study on Energy Efficiency in Buildings (Florida Solar Energy Center), 2016) — https://www.aceee.org/files/proceedings/2016/data/papers/8_163.pdf
  - 플로리다 고온다습 기후에서 Nest 25곳+Lyric 2곳을 서브미터링으로 장기 평가한 결과 냉난방 절감 평균 9.5%였고, 냉방 절감(22개 Nest 사이트 기준 약 9.3%)은 사이트 간 편차가 매우 컸다. 남부 캘리포니아 대규모 표본에서는 Nest가 1.16 kWh/day(11.3%) 냉방 절감을 보였다.
  - → tempio: 상태 피드백 없는 자율 온도제어의 현장 절감치는 평균 한 자릿수 후반~10%대이고 매장별 편차가 크므로, tempio 파일럿에서 매장별 서브미터링 검증 없이 일률적 절감률을 약속하면 안 된다.
- **Analysis of indoor set-point temperature of split-type ACs on thermal comfort and energy savings for office buildings in hot-humid climates** (Energy and Built Environment, Vol. 4, No. 3, pp. 368–376 (Amoabeng et al.), 2023) — https://www.sciencedirect.com/science/article/pii/S2666123322000162
  - 고온다습 기후 사무실의 split AC 실험에서 외기 35°C 조건의 최적 setpoint는 25°C, 하한은 21°C였고, setpoint는 26°C를 넘지 않아야 쾌적이 유지됐다. 25°C에서 EER 3.0으로 효율이 가장 좋았고, setpoint를 올릴수록 냉방부하·전력이 감소했다.
  - → tempio: tempio의 L/M/H=22/23/24°C 정책은 문헌 최적점(25°C)보다 낮은 쪽에 몰려 있어, ECO 모드에서 24–25°C까지 허용하는 상향 여지가 정량적으로 정당화된다.
- **Thermal adaptation of different set point temperature modes and energy saving potential in split air-conditioned office buildings during summer** (Building and Environment, 2022) — https://www.sciencedirect.com/science/article/abs/pii/S0360132322007958
  - 여름철 split AC 사무실에서 재실자의 열적응을 고려해 setpoint를 합리적으로 상향하면 전력 소비를 26.4–35.2% 절감할 수 있음을 보였다.
  - → tempio: 정책 레벨(L/M/H) 간 1–2°C 차이가 곧 수십 % 단위의 절감 차이로 이어지므로, tempio는 틱 로직보다 점주가 어느 정책 레벨에 머무는지를 유도하는 UX가 절감 효과의 주 변수다.
- **Occupant-Centric Control of Split Air Conditioners, Personal Desktop Fans and Lights Based on Wi-Fi Probe Technology** (Buildings (MDPI), Vol. 15, No. 23, 4285, 2025) — https://www.mdpi.com/2075-5309/15/23/4285
  - 다인 사무실 16일 실험에서 Wi-Fi 프로브 재실감지(정확도 97.0%) + IoT로 split AC를 재실 기반 제어해 베이스라인 대비 39.9–41.6% 에너지 절감을 달성했고, 열쾌적은 베이스라인과 유사했다.
  - → tempio: split AC를 외부 IoT 액추에이터로 레트로핏 제어하는 tempio와 가장 유사한 최신 사례로, 존 단위 재실 신호를 규칙에 편입하면 40% 수준까지 절감 상한이 열림을 보여준다.
- **Energy-Efficient Thermostats for Room-Level Air Conditioning** (SmartObjects '18 workshop (CHI 2018), Milan Jain, 2018) — https://arxiv.org/abs/1805.06284
  - 룸 단위 에어컨(리모컨 setpoint 제어형)에 grey-box 열모델을 얹은 스마트 서모스탯이 절전 모드에서 AC 에너지 26% 절감, 사용자 경험 우선 모드에서 재실자 불쾌감 23% 감소를 달성했다.
  - → tempio: IR 리모컨형 룸 AC라는 동일한 제어 인터페이스에서, 방의 열특성을 grey-box로 학습해 setpoint를 대신 정해주는 방식이 tempio v2의 자연스러운 진화 경로임을 보여준다.
- **Residential Indoor Humidity During Cooling Operation: Energy Benefits Without Compromising Comfort, Health, or Materials** (Buildings (MDPI), Vol. 15, No. 24, 4470, 2025) — https://www.mdpi.com/2075-5309/15/24/4470
  - 냉방 시 실내 상대습도 상한을 통상 권고치 50%보다 높은 60%로 운용해도 쾌적·건강·자재 리스크 증가 없이 측정 가능한 냉방 에너지 절감이 가능함을 보였다 (제습은 냉방의 부산물이므로 과도한 습도 목표가 과냉방을 유발).
  - → tempio: tempio의 RH 65% soft gate는 문헌 상한 60%보다 관대하므로, 60–65%를 완충 밴드로 두고 RH가 낮을 때는 setpoint를 올리는(역방향 보상) 규칙까지 확장할 근거가 있다.

### 인버터/정속 부분부하 효율·듀티사이클 (8편)

- **An experimental investigation of energy saving potentials for room type variable-speed air conditioners in public offices: A case study from Istanbul (Yurtseven, Erkin, Acuner, Mete, Onaygil)** (Energy and Buildings, Vol. 68, pp. 165-171, 2014) — https://www.sciencedirect.com/science/article/abs/pii/S0378778813005963
  - 이스탄불 공공 사무실 2개 동일 조건 룸에서 2012-07-31~10-02 필드 계측: 인버터 AC가 정속(비인버터) AC 대비 에너지 11~38% 절감. 실사용자 행동·실제 환경이 반영된 필드 테스트로, 절감폭은 일간 온도 변동(부분부하 비율)에 크게 좌우됨.
  - → tempio: tempio 파일럿에서 매장별 절감률이 11~38%처럼 넓게 흩어질 것을 전제로, 부하 변동이 큰 식당(점심/저녁 피크)일수록 인버터 부분부하 이득이 커진다는 근거.
- **Comparison of energy consumption between non-inverter and inverter-type air conditioner in Saudi Arabia (Almogbel et al., KACST)** (Energy Transitions (Springer), 4:191-197, 2020) — https://link.springer.com/article/10.1007/s41825-020-00033-y
  - 제다 사무실 2개 동일 룸(14.7 m², 18,000 BTU 동일 용량)에서 7/16~10/31 108일 24/7 계측: 인버터가 비인버터 대비 최대 44% 절감(연 환산 3,471 vs 6,230 kWh). TEWI 분석으로 CO2 배출 49% 절감.
  - → tempio: 고온·고부하 환경에서도 인버터의 절대 kWh 격차가 크다는 필드 증거 — tempio가 정속기 매장에서는 듀티사이클형 절감, 인버터 매장에서는 설정온도 유도형 절감으로 전략을 갈라야 함.
- **Feasibility Study on Variable-Speed Air Conditioner under Hot Climate based on Real-Scale Experiment and Energy Simulation (Yoon, Lim, Qahtani, Nam 연구그룹)** (Energies (MDPI), 12(8), 1489, 2019) — https://www.mdpi.com/1996-1073/12/8/1489
  - 실규모 밀폐 시험실에서 설정온도 26.0°C 고정, 리야드 냉방기간 9개월·서울 냉방기간 4개월 비교(동일 실험이 Almogbel et al. 2020에 교차 인용됨): 인버터 절감률 리야드 18.3~47.1%, 서울(6~9월) 36.3~51.7%. 절감 효과는 일/계절 부하 변동에 크게 의존하며 고온 기후에서도 경제성 확인.
  - → tempio: 한국(서울) 냉방기간 데이터로 36~52% 절감이 확인된 드문 사례 — tempio의 한국 식당 파일럿 기대 절감 범위 산정과 26°C대 설정온도 운용의 직접 벤치마크.
- **Residential Equipment Part Load Curves for Use in DOE-2 (Henderson, Huang, Parker), LBNL-42175** (Lawrence Berkeley National Laboratory report, 1999) — https://simulationresearch.lbl.gov/dirpubs/42175.pdf
  - 온오프 사이클링 기기의 부분부하 효율은 PLF = 1 − Cd(1−PLR). SEER 절차 기본 Cd=0.25는 기동 시정수 τ=76초·최대 3.125 cycles/hr에 해당하고 최소 연속운전 4.8분을 내포. 현대 기기는 τ=40~60초로 Cd 0.10~0.2, 플로리다 30가구 실측 평균 사이클률 2.5회/시간. 오프사이클 대기전력 40W(pr=0.01)~120W만으로도 저부하 효율이 급락.
  - → tempio: tempio 5분 틱 규칙에서 IR 모드 전환(HOLD↔BOOST↔ECO) 최소 유지시간을 2틱(10분) 이상으로 잡아 사이클률을 시간당 2~3회 이하로 억제해야 Cd형 기동손실을 피한다는 정량 근거.
- **Can SEER Be Saved? (Sachs, Henderson, Shirey, Nadel, Jaynes)** (ACEEE Summer Study on Energy Efficiency in Buildings, pp. 1-272~, 2006) — https://www.aceee.org/files/proceedings/2006/data/papers/SS06_Panel1_Paper24.pdf
  - 단속(정속)기 SEER = (1 − 0.5·Cd)·EER82로, 82°F(27.8°C)에서 50% 부하 사이클링을 가정. 기본 Cd=0.25이나 현대 장비 실측 Cd는 0.10~0.15. SEER는 습도(잠열) 제어를 전혀 반영하지 않고, 실내 습구 67→63°F 보정만으로 계절효율 예측이 약 2% 하락 — 정격과 필드 효율의 괴리를 체계적으로 지적.
  - → tempio: 정격(EER/SEER) 스펙만으로 매장별 절감을 예측하지 말고 tempio 존센서+전력 실측 기반으로 검증해야 하며, 습도(잠열) 부하는 정격 밖 변수이므로 RH 65% soft gate 같은 별도 규칙이 정당하다는 근거.
- **Effects of Air Conditioner Sizing on Energy Consumption and Peak Demand in a Hot-Dry Climate (Townsend & Ueno, Building Science Corp.)** (ACEEE Summer Study on Energy Efficiency in Buildings, pp. 1-291~, 2008) — https://www.aceee.org/files/proceedings/2008/data/papers/1_9.pdf
  - 캘리포니아 레딩 13가구 3개월 계측: 표준 관행 용량(Manual J의 155~184%) 대비 적정화(135~152%) 그룹은 가동시간이 더 길지만 에너지 소비는 동일, 대규모 적용 시 유틸리티 피크 감소. 과대용량의 짧은 사이클링은 잠열(제습) 능력을 떨어뜨림. 선행연구: 플로리다 308가구에서 용량 150%→120% 축소 시 5.6% 절감(James 1997), 덕트 위치 따라 2~3% 또는 무시 가능(Sonne 2006).
  - → tempio: 식당에 흔한 과대용량 에어컨은 짧은 사이클링으로 제습이 나빠지므로, tempio는 깊게 냉각 후 끄는 버스트 대신 '길고 얕은' 운전(설정온도 22~24 유지)을 유도하는 편이 습도·피크 모두에 유리.
- **Low-Load Efficient Heat Pumps: A field data and product teardown exploration of why some heat pumps excel under part-load conditions (Dymond, Luker, Schoenbauer, Bush, Vadder, Weber — NEEA/DOE)** (ACEEE Summer Study on Energy Efficiency in Buildings, 2024) — https://www.aceee.org/sites/default/files/proceedings/ssb24/pdfs/Low-Load%20Efficient%20Heat%20pumps%20-%20A%20field%20data%20and%20product%20Teardown%20exploration%20of%20why%20some%20heat%20pumps%20excel%20under%20part-load%20conditions.pdf
  - 부분부하 효율 25% 개선 시 연간 에너지 6%(혹한 기후)~17%(온화 기후) 절감. 같은 HSPF2 정격이라도 최소용량 COP(MinCapCOP47)는 3.0~6.0으로 2배 차이 — 정격 지표가 부분부하 성능을 못 잡아냄. 우수 기기는 '난폭한 사이클링 없이' 압축기·팬을 최소 출력으로 모듈레이션하는 제어를 갖췄고, 이는 하드웨어 가격 차이가 아니라 제어 알고리즘 차이로 확인됨(도매가와 무상관).
  - → tempio: 부분부하 성능은 제어 로직이 결정한다는 직접 증거 — tempio(제어 계층)의 가치 근거이며, 인버터기에는 OFF/ON 강제 대신 설정온도 유도로 기기 자체 모듈레이션을 살리는 규칙이 맞음.
- **Utility control of residential cooling: resident-perceived effects and potential program improvements (Kempton et al., 뉴저지 DLC 파일럿)** (Energy and Buildings, Vol. 18, 1992) — https://www.sciencedirect.com/science/article/abs/pii/0378778892900148
  - 뉴저지 유틸리티 직접부하제어(DLC) 파일럿에서 자원 가구 에어컨을 원격 듀티사이클링(통상 off 비율 25~50%): 실내온도는 78.4→79.0°F(약 25.8→26.1°C, +0.3°C)로 소폭 상승, 불쾌 응답은 7%→15%로 증가. 가장 더운 날 16% 가구는 자연 듀티사이클이 이미 0.5 미만이라 50% 컷으로는 절감이 안 나옴.
  - → tempio: tempio ECO(오프 비율 ≤50% 듀티사이클)의 체감 영향이 +0.3°C 수준으로 작다는 필드 근거이자, 고부하 매장에선 듀티사이클 절감이 0에 수렴하므로 존센서 온도로 효과를 검증해야 한다는 경고.

## 4. Fable 3렌즈 평가 (루브릭 기준, 워크플로 52 에이전트)

### 열쾌적·습도 (ASHRAE 55 준수, RH 65% 게이트, 온도 드리프트, PRE_CLOSE 송풍 습도 영향) — 평균 7.6/10

| 기준 | 점수 | 근거 요약 |
|---|---|---|
| TC-1 | 7/10 | 설정 구조는 밴드 준수에 유리: L/M/H=22/23/24가 정책 setpoint 23±1.0°C 밴드와 일치하고(스펙 §10), command_for_mode가 IR setpoint를 이 3값으로만 제한(zone_rule_control.py:110-119). BOOST 트리거 M+0. |
| TC-2 | 7/10 | 한 틱 한 단계 이동이 _next_mode에 구조적으로 강제됨(zone_rule_control.py:150-172): HOLD↔BOOST, HOLD↔ECO만 허용, H↔L 직접 점프는 과냉 보호용 BOOST→ECO 단 하나(스펙 §4). setpoint 계단은 1°C/틱(≥5분) + f |
| TC-3 | 6/10 | RH 65% soft gate 구현 존재: rh_gate_pct=65.0(zone_rule_control.py:38), soft ECO 진입은 fresh 2회 모두 RH<65일 때만(_rh_gate_passes, :127-133), RH 미상은 fail-closed로 HOLD 유지(냉방 |
| TC-4 | 9/10 | 과냉 방지 플로어가 다중으로 구현됨: (a) BOOST 중 fresh 2회 T<L(22) → ECO(24) 직행(zone_rule_control.py:158-160, 유일한 2단계 점프 허용), (b) ECO 중 T<L이면 RH 높아도 ECO 유지 '과냉 방지 > 습도'(:166-167 |
| TC-5 | 10/10 | 단방향 soft gate 요건 완전 충족. RH gate는 '65% 이상이면 ECO 차단·HOLD 복귀'만 수행하고(zone_rule_control.py:154, 170-171), RH 하향 목표 추적 로직이 어디에도 없음. DRY 모드는 v1 명시 제외(스펙 §1: '기종별 동작 상이 |
| EQ-2 | 8/10 | 습도 대응의 부분부하 품질이 설계 원칙 수준에서 정합: FAN 스윙(COOL↔FAN 왕복)을 '젖은 코일 재증발로 습도 악화'로 폐기하고(스펙 §1) COOL-only setpoint 조절 채택 — Shirey & Henderson 2004의 t_wet≈12분·짧은 사이클 제습 무효 원 |
| OP-2 | 6/10 | 주방 분리는 우수: CLOSED 주방 FSM이 28/25°C 3°C 히스테리시스 별도 존 그룹으로 동작(kitchen_rule_control.py:54-143), 존별 독립 FSM(스펙 §4 '자기 zone 센서만')이라 한 존 과열이 다른 존 BOOST를 유발하는 rogue zone  |

### 에너지 절감 관점 (setpoint 전략, ECO 실효성, deadband, 기동정지, 부분부하 효율) — 평균 5.4/10

| 기준 | 점수 | 근거 요약 |
|---|---|---|
| EN-1 | 5/10 | ECO(H=24)가 존재하고 RH<65% 게이트 후 진입(스펙 §4, zone_rule_control.py:150-156)하나 구조가 'higher-first'가 아니라 mid-first: 콜드스타트·복구 진입점이 HOLD(M=23)(스펙 §4:99, :206)이고 ECO 진입은 T≤2 |
| EN-2 | 3/10 | HOLD→BOOST 트리거 M+deadband=23.5(정책 +0.5K, zone_rule_control.py:151)는 합격 기준 '정책 +1.0K 이상' 미달, BOOST 해제는 T≤M=23.0 정각(:161)으로 '정책 −0.5K 이하' 미달. 밴드 폭 ±0.5K는 불합격 경계선에 |
| EN-3 | 6/10 | no-op 기본은 충족: 같은 desired는 재발행하지 않음(스펙 §4:100, usecase _sync_zone :404 'not changed and not reassert → 발행 없음'), 밴드 내에서는 상태·명령 유지. 비대칭 로직도 존재(진입 M+db vs 복귀 M). 그러 |
| EN-4 | 8/10 | PRE_OPEN/OPEN/PRE_CLOSE/CLOSED 명시적 상태머신(control_phase.py, 스펙 §3) + CLOSED 일반 존 OFF + 주방 28/25°C(3°C 밴드) 보호 FSM(kitchen_rule_control.py:32-35) — G36 존 그룹 운영모드 형식 |
| EN-5 | 5/10 | 얕은 선냉 충족: PRE_OPEN 블라스트가 L=22(정책 하한, pre_open_rule.py:51-53)로 하한 미만 금지 만족, T≤M 도달 시 M/AUTO 완화 후 L 복귀 없음(:41-49)으로 오버슈트 억제. 목적도 kWh 절감이 아닌 오픈 시 쾌적(고객 요구)으로 명시. 감 |
| EQ-1 | 5/10 | min_command_interval_seconds=300(usecase :245-247)이 유일한 전환 억제인데 틱 주기(300초)와 동일해 매 틱 방향 반전 허용 — 합격 기준 '냉방 강화 후 최소 2틱(10분) 반대 방향 금지' 미충족. 사이클 수 추정 로깅 없음(불합격 판별 자체 |
| EQ-2 | 7/10 | RH≥65% 대응이 짧은 펄스가 아니라 'ECO 진입 차단 + HOLD(COOL M) 연속 완만 냉방 유지'(스펙 §4:94 '냉방 지속=제습 지속', zone_rule_control.py:154·:170) — 합격 기준 'BOOST보다 HOLD 연속 완만 냉방 우선'을 정확히 충족.  |
| OP-1 | 5/10 | 영업시간 외 OFF 보장(CLOSED 진입 엣지 OFF, usecase :307-315) + schedule 미설정 시 가짜 기본값 없이 미시작(:167-170, 스펙 §2) + 재실 신호 자체를 안 쓰므로 'OFF 하드 트리거 금지' 자동 충족. special_days/공휴일/브레이크 |
| OP-3 | 5/10 | 측정 기반 베이스라인은 충족: '23°C 고정 기준일과 kWh 비교'(스펙 §4:107-108) + shadow 3-7일 → canary 단계 배포(§13) + 'kWh와 22-24°C 유지시간 동시 개선' 이중 성공 기준(§13:231) — 시뮬레이션 베이스라인 금지 취지 부합. 감점 |

### 제어공학·강건성 (히스테리시스 안정성, 단주기 보호, fresh 2회/stale 규칙, 단방향 IR 재단언, 상태 복구, 엣지 케이스) — 평균 6.4/10

| 기준 | 점수 | 근거 요약 |
|---|---|---|
| TC-2 | 8/10 | 한 틱 한 단계 규칙이 FSM 구조로 강제됨(zone_rule_control.py:150-172, 스펙 §4 'H↔L 직접 점프 금지'), L/M/H=22/23/24라 setpoint 계단이 정확히 1°C — ASHRAE 55 드리프트 한도(1.1°C/15min) 이내 설계. 유일한 2 |
| TC-3 | 4/10 | RH 65% 게이트 자체는 fresh 2회 + RH 미상 시 보수 처리로 구현(zone_rule_control.py:126-139, 스펙 §4). 그러나 루브릭이 요구하는 62-65% 히스테리시스가 없음: ECO 진입 차단과 ECO→HOLD 복귀가 동일 임계 65% 단일값(zone_ru |
| TC-4 | 7/10 | 과냉 플로어 존재: fresh 2회 T<L이면 BOOST에서 ECO 직행(zone_rule_control.py:159-160), ECO는 RH 높아도 유지(166-167, '과냉 방지 > 습도' 스펙 §4) — Building and Environment 2021의 24°C 미만 과냉  |
| TC-5 | 9/10 | 단방향 soft gate가 스펙·코드 양쪽에서 엄격: RH는 ECO 진입 차단과 ECO→HOLD 복귀에만 쓰이고(zone_rule_control.py:154,170), 'RH만으로 BOOST/L/DRY 명령 금지'가 스펙 §4에 명문화, DRY 모드는 v1 제외(스펙 §1 — IR 상태 |
| EN-2 | 4/10 | 비대칭 방향은 맞으나 폭이 좁음: HOLD→BOOST 진입 M+0.5=23.5, BOOST→HOLD 해제 M=23(zone_rule_control.py:151,161, deadband 0.5 스펙 §10) — 루브릭 합격선(재냉방 트리거 ≥ 정책+1.0K)에 미달하고, 에어컨 내장 데드 |
| EN-3 | 6/10 | 밴드 내 no-op 기본은 충족: 같은 desired는 재발행 안 함(rule_auto_control_usecase.py:395-405 changed 판정, 스펙 §4 '같은 desired command는 재발행하지 않음'). trim(ECO 진입)은 RH gate까지 통과해야 해 re |
| EN-4 | 8/10 | 명시적 상태머신 충족: phase resolver 순수 함수(control_phase.py:26-78, 반개구간·브레이크타임·special_days·안전 강하 CLOSED), CLOSED 진입 엣지 OFF + 발행 실패 존은 상태 미갱신 → 다음 틱 재시도 자기치유(rule_auto_c |
| EQ-1 | 6/10 | 아키텍처 차원 보호가 강점: OPEN은 COOL-only setpoint 조절이라 소프트웨어가 압축기 OFF/ON을 직접 왕복시키지 않고(스펙 §1 FAN 스윙 폐기 근거), 주방 28/25 3K 히스테리시스(kitchen_rule_control.py:33-34)는 EA Technolo |
| EQ-2 | 7/10 | RH≥65% 대응이 짧은 펄스가 아니라 'HOLD 유지(COOL(M) 연속)'(스펙 §4 RH soft gate: 냉방 지속=제습 지속) — Shirey & Henderson 2004의 t_wet≈12분·가동률 40% 조건에 부합하는 완만 연속 냉방 우선 설계이고 BOOST 남발 없음. |
| RB-1 | 4/10 | 30분 재단언은 구현됨(REASSERT_SECONDS=1800, rule_auto_control_usecase.py:56,396-403; non-OFF만, desired 변경 시 타이머 리셋, PRE_CLOSE FAN·VENTING 제외 — 스펙 §7 정확) + 발행 실패 시 다음 틱  |
| RB-2 | 7/10 | 강점 다수: stale 600초 컷 + 미래 timestamp 30초 skew 거부(zone_rule_control.py:50-67, clock skew 엣지 방어), PARTIAL은 전이 보류(스펙 §6 '관측 1개뿐이면 stale 단정 안 하되 보류'), BOOST 중 stale → |

## 5. 개선안 적대검증 결과 (반박자 2인 패널)

제안 17건 중 **생존 1 / 기각 16**. 기각 다수는 "setpoint 전환 ≠ 압축기 사이클" 범주 오류 교정, 이미 구조적으로 억제된 채터링에 대한 중복 방어, 문헌 수치의 방향 오적용이었다.

### ✅ 생존: fresh 쌍 선택을 '최신 2개 고정'에서 '간격 조건 만족 쌍 탐색'으로 변경 (영구 PARTIAL 동결 방지)

- 문제: classify_freshness/fresh_pair(app/core/domain/services/zone_rule_control.py:70-107)가 정렬된 최신 2개 관측만 보고, usecase는 get_recent_observations(node_ids, per_node=2)(app/core/application/control/rule_auto_control_usecase.py:188)로 딱 2개만 조회한다. 센서 보고 주기가 60초 미만(예: 30초)이면 최신 2개 간격이 항상 obs_min_gap(60초) 미달 → 영구 PARTIAL → OPEN FSM·주방 FSM이 무기한 동결된다. stale도 아니어서 fail-safe조차 발동하지 않는 가용성 사각지대.
- 제안: usecase의 조회를 per_node=6으로 늘리고, zone_rule_control.py의 쌍 선택 로직을 '최신 유효 관측 + 그보다 60~600초 이전인 가장 최근 관측'을 탐색하는 방식으로 변경(ordered[1] 고정 참조 제거). classify_freshness는 그런 쌍이 존재하면 FRESH_PAIR, 최신만 fresh면 PARTIAL 유지. 기존 단위테스트에 '30초 간격 고빈도 관측 6개 → FRESH_PAIR 성립' 케이스 추가.
- 근거: Shinoda et al. 2021 (Energy and Buildings 231): 상용 센서 간 특성 편차가 제어 품질의 전제 조건 — 센서 cadence 가정이 하드코딩되면 기기 교체·펌웨어 변경만으로 제어가 죽는다. RB-2 루브릭의 'stale 센서로 판정 지속 금지'의 쌍대 문제(fresh인데 판정 불능)로, fail-operational 설계 원칙.
- 기대효과: 센서 보고 주기 30~600초 전 구간에서 FSM 전이 지연 상한을 2틱(10분) 이내로 보장. 현재 구조 대비 고빈도 센서 환경에서 제어 가용성 0% → 100%.
- **반영 완료** (`4756509`) — 파일럿 센서 30초 보고 주기에서 FSM 영구 동결을 막는 치명 수정.

### 기각 목록 (사유 1줄)

- ❌ `comfort-1` RH gate 히스테리시스 밴드 도입 (진입 62% / 복귀 65%): 채터링 시나리오·문헌 근거·실익 세 축이 모두 흔들린다. (1) 실패 시나리오가 과장됨: "센서 노이즈 ±2-3%RH"는 통상 RH 센서의 절대 정확도(바이어스) 스펙이지 단기 반복성(노이즈)이 아니다 — SHT계열 반복성은 ±0.1~0.25%RH 수준이라, 60~60
- ❌ `comfort-2` PRE_CLOSE 송풍 습도 조건부화 (존 RH≥62%면 FAN 생략, COOL 유지 후 마감 OFF): 1) 문헌이 제안의 결론을 지지하지 않는다 — 오히려 뒤집는다. FSEC 1987/Shirey & Henderson의 요지는 "젖은 코일 위 송풍 → 수분이 실내로 재증발"인데, 이 수분의 종착지가 문제의 본질이다. FAN을 돌리면 코일 수분이 30분간 실내 공기로 빠
- ❌ `comfort-3` RH gate 내부 판정을 절대습도(습도비 12 g/kg) 기준으로 전환: 핵심 반박: 제안이 내세운 "±1.4 g/kg 판정 편차(22↔24°C)"는 setpoint와 존 센서 온도를 혼동한 것이다. RH gate는 IR setpoint(22/23/24)가 아니라 존 관측 온도로 판정되는데, FSM 온도 조건이 gate의 실제 동작 구간을 
- ❌ `comfort-4` 과냉 전이의 min_command_interval 억제 면제: 전제 시나리오가 실운전에서 사실상 발생 불가능하고, 스펙 해석도 틀렸다.  1) 억제가 걸리는 타이밍 창이 사실상 없다. 판정은 5분 경계 정렬 틱(control_scheduler.py: seconds_until_next_boundary)에서만 일어나고, last_ac
- ❌ `comfort-5` 존별 쾌적 KPI 시계열 로깅 (밴드 체류·드리프트율·RH 초과) 사이클 로그에 추가: 핵심 전제가 사실과 다르다. (1) "TC-1/2/3 어느 것도 산출할 수 없다, 측정 스키마가 없다"는 주장은 틀렸다 — `sensor_readings` 테이블(postgres_rule_control_repository.py:92-104)이 node_id/temper
- ❌ `energy-1` BOOST 데드밴드 확대·비대칭화 (±0.5K → 진입 +1.0K / 해제 −0.5K): (1) 플래핑 전제가 허구: 현행 설계는 이미 진입 23.5/복귀 23.0의 0.5K 히스테리시스이고(zone_rule_control.py:151,161, 스펙 §4 "왕복은 비대칭 복귀 임계(M)가 막는다"), fresh 2회+5분 틱+min_command_inter
- ❌ `energy-2` ECO 체류 연장 — higher-first에 가깝게 전이 임계 이동: (1) 전제가 미검증 추측이다. "H=24로 두면 존온도가 곧 23.0을 넘어 ECO 체류가 0.5K뿐"이라는 문제 진술은 스펙 자체의 물리 논거(§4:104-106 — 에어컨 천장 흡입 센서가 존 센서보다 1~3°C 높게 읽음)와 충돌한다. IR setpoint 24
- ❌ `energy-3` PRE_OPEN 리드타임 10분 → 30분(얕은 선기동) + 기동→도달 로그: 1) 문헌 인용이 주장 방향과 반대다. Optimal start 문헌(PNNL-25985 5.9%, Kim et al. adaptive optimal start)의 절감은 '과잉 선기동 리드타임을 데이터로 줄여서' 나온 수치다. 이 개선안은 그 문헌을 '고정 리드타임을
- ❌ `energy-4` 방향 반전 최소 홀드 600초 — 단주기 방지 강화: 핵심 반박 4가지. (1) 문헌-주장 불일치: EA Technology/DECC 2012와 LBNL-42175의 COP 30-40% 하락은 '압축기 ON/OFF 사이클' 실측이다. tempio OPEN FSM은 HOLD/BOOST/ECO 전부 COOL 유지·전원 ON 
- ❌ `energy-5` 절감 검증 프로토콜 보강 — 도수일(CDD) 정규화 + A/B 최소 7-14일 명문화: (1) 대외 신뢰성 리스크는 스펙 §4가 이미 "계측 전 외부 문구 사용 금지"로 차단했고 개선안도 이 표기를 유지한다고 하므로, 남는 실익은 측정 정밀도뿐인데 제안된 설계로는 그 정밀도가 나오지 않는다. (2) 파일럿 1매장 + 매장 전체(주방 포함) 계측에서는 식당
- ❌ `energy-6` 모드 체류시간·전환 로그로 밴드 A/B 실측 기반 마련: 핵심 주장("검증할 데이터가 없음")이 코드 실측과 어긋난다. (1) rule_auto_control_usecase.py:551-570의 control_ir_send 이벤트가 발행 건별로 aircon_id·타임스탬프·reassert 플래그를 이미 구조화 로그로 남기고,
- ❌ `controls-2` HOLD→BOOST 진입 임계를 M+1.0K로 상향한 비대칭 광밴드 (boost_deadband_c 분리): (1) 인과 오류: HOLD↔BOOST는 IR setpoint(COOL 23↔22) 교체이지 압축기 on/off가 아니다. 압축기 사이클은 에어컨 내장 서모스탯(천장 흡입구, zone보다 1~3°C 높게 읽음 — 스펙 §4)이 결정하며, zone 23.5°C 상황이면 
- ❌ `controls-3` RH 게이트 히스테리시스: 진입 차단 65% / ECO 재허용 62% 이중 임계: 핵심 실패 시나리오와 문헌 적용이 모두 과장이고, 제안된 62% 진입 임계는 측정 없는 실질적 절감 손실을 낳는다.  (1) "5분 주기 ECO↔HOLD 교대"는 구조적으로 이미 억제돼 있다. fresh 2회 쌍 판정(zone_rule_control.py:122-139
- ❌ `controls-4` 안전 방향 강등의 증거 요건 비대칭화: 과냉 강등은 fresh 관측 1개로 허용: [결론] 이 개선안은 (1) 발생 확률이 극히 낮은 복합 시나리오를 겨냥하면서, (2) 그 시나리오에서조차 이득이 최대 1~2틱 수준이고, (3) 자기 전제(지속 PARTIAL) 하에서 더 나쁜 새 실패 모드(단일 오검출로 ECO 강등 후 복귀 불능)를 만들며, (4)
- ❌ `controls-5` BOOST 최소 체류 2틱(600초) 도입 — 5분 왕복 setpoint 채터링 차단: 1) 핵심 전제가 범주 오류다 — setpoint 전환 ≠ 압축기 사이클. HOLD/BOOST/ECO 세 상태 모두 COOL 모드 유지이고 IR은 setpoint(22↔23)만 바꾼다. 압축기 on/off는 에어컨 내장 서모스탯이 천장 흡입구 센서 기준으로 결정하며, 
- ❌ `controls-6` 온도 기울기 기반 액추에이션 검증 루프 (BOOST/PRE_OPEN 블라스트 미적용 탐지): 결론: 이 검증 루프는 물리적으로 판별력이 없는 신호(−0.3°C/10min)에 FSM 상태·타이머·재전송 경로를 추가로 얹는 것이라 기각한다. 핵심 반박 4가지.  [1] 검출기가 측정하려는 것을 측정하지 못한다 (물리적 결함). HOLD→BOOST 전이는 setpo

## 6. codex(GPT 5.6) 독립 평가 트랙

Fable과 별개로 codex가 문헌 34편 조사 + 스펙·코드 직접 독해 + **코드 경로 실행 재현**으로 독립 평가했다.

- 1차 평가: **4.2/10** — "shadow/canary 후보로는 타당하나 실매장 자동제어를 켜면 안 됨"
- 실행 재현으로 발견한 P0 버그 6건: MQTT publish를 ACK로 오인, **마감 후 주방 존 OFF 미발행(냉방 무기한 방치)**, 주방 콜드스타트 기준 OFF 누락, OPEN 콜드스타트 즉시 BOOST(스펙 위반), 미래 timestamp 관측 허용, 센서 미페어링 미검증
- P1 7건: 오버라이드 만료 지연, shadow FSM 미검증, 주방 상태 OPEN 오염, 파라미터 미검증, PRE_CLOSE 재단언 누락 등

## 7. 크로스 토론 최종 합의 (Fable ↔ codex)

| 쟁점 | Fable 입장 | codex 최종 |
|---|---|---|
| RH 이중임계 60/65+이슬점 | 기각 (60%는 에너지 페널티 비선형, 채터링 이미 억제) | **수용** — 65% 단일 soft gate 유지. 단 "62.1이 기계냉방에 65% 규범"은 과장 — 62.1-2022 핵심은 이슬점 15°C, 65%는 증발냉각 조항. 65%는 표준 인용이 아니라 "ECO 차단용 보수적 제품 임계값"으로 표기 |
| deadband 확대·dwell 900s·최소체류 | 기각 (setpoint 전환 ≠ 압축기 사이클 — 범주 오류) | **수용** — 자기 제안 철회. 오버슈트는 canary 실측으로 |
| PRE_CLOSE FAN 기본값 | 유지 (고객 명시 요구) | **수용** — RH 상승 폭은 파일럿 지표로 실측 |
| ACK 통합 | — | **선택지 1 합의**: last_publish_at 정직화 + 30분 재단언 + canary 관찰. 실제 ACK 루프(pending_cmd_id+process_ack+timeout)는 v2. 주방 최초 냉방 명령 유실 시 최대 30분 지연 가능 → 주방 canary는 유인 관찰 필수 |

**수정 반영 후 codex 재채점: 8.6/10** (1차 4.2 → 8.6). "알고리즘 설계는 canary 후보 수준. 남은 위험은 알고리즘이 아니라 실제 DB·MQTT·IR·기종 반응."

## 8. 사이클 1에서 반영된 코드 변경

| 커밋 | 내용 |
|---|---|
| `2d8dcdf` | OPEN 콜드스타트 HOLD 강제 + 미래 관측 거부 |
| `e5f0cc6` | 주방 CLOSED 진입 OFF·콜드스타트 OFF·OPEN 복귀 리셋, 오버라이드 엣지 즉시 반영, 미페어링 미시작, 파라미터 상호검증, shadow in-memory 연속성 |
| `4756509` | fresh 쌍 탐색(30초 센서 동결 방지) — Fable 검증 유일 생존 개선안 |
| `34f6c68` | last_publish_at 정직화(alias 호환) + shadow 가상 publish 재단언 시뮬레이션 |

## 9. Live canary 게이트 (codex 최종 판정 — 조건부 GO)

1. ~~last_publish_at 정직화 + shadow 재단언 시뮬레이션~~ (`34f6c68` 완료)
2. DB 연결 환경에서 migration smoke + 규칙제어 repository 통합 7건 통과 (throwaway 컨테이너에서 완료 — 프로덕션 migration은 별도 승인)
3. 3~7일 shadow — NOT_CONFIGURED·stale 비율·phase·override·예상 재단언 로그 확인
4. allowlist를 파일럿 매장 1개 store ID로 제한
5. L/M/H=22/23/24·schedule·주방 UUID·페어링 확인 + IR toggle 아님 확인 (LG2 절대상태 — 펌웨어 IR 분석으로 기확인)
6. 일반 존 1대 canary → 주방 FSM 유인 관찰 canary → 전매장 (즉시 flag OFF 담당자 대기)

## 10. 미확정·후속 (v2 백로그)

- 실제 ACK 루프 (pending_cmd_id + process_ack + 30초 timeout 재시도)
- adaptive optimal start (고정 10분 → 열관성 학습 기동)
- TOU/피크 선냉 (요금제·전력계 확인 후), MPC (4~8주 데이터 후), 주방 환기/DCKV 통합
- business_hours ↔ schedule.operating 정본 통일 (별도 PR)
- "오늘 매장 데이터와 비교" — 이 머신에서 prod DB 접근 불가로 미수행. 접근 확보 후: 자동제어 전 존온도 vs 설정온도 차이 로깅(과냉 정도 = 절감 여지 사전 검증), 23°C 고정 baseline과 kWh 비교
