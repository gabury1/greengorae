# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (에러 계약)   [폴더: error]
# 왜 이 레이어인가: 이 파일은 error 패키지의 공개 표면(facade)이다. 에러코드 체계
#   (BaseErrorCode 및 도메인별 코드들)와 공용 예외(AppException)를 한곳에 모아 re-export만 한다.
#   에러/예외는 모든 레이어(도메인·애플리케이션·어댑터)가 던지고 받는 횡단 관심사라, 특정
#   레이어에 귀속되지 않고 Common에 존재한다.
# 의존 규칙: Common은 어느 레이어에도 종속되지 않는 순수 유틸/계약이어야 하고, 반대로 모든
#   레이어가 Common을 자유롭게 참조할 수 있다(안쪽 도메인이 import해도 안전할 만큼 인프라 무의존).
# 경계 점검: ✅ import 대상이 전부 같은 app.common.error 서브모듈뿐 —
#   adapters/application/domain·fastapi·sqlalchemy 등 바깥이나 인프라를 일절 참조하지 않아 크로스커팅 계약의 순수성을 지킨다.
# ═══════════════════════════════════════════════════════

"""error 패키지 공개 API 취합 지점.

목적: 에러코드와 예외를 흩어진 서브모듈에서 끌어와 `app.common.error` 한 경로로 노출,
      호출측이 내부 파일 구조(error_code vs errorcode)를 몰라도 되게 한다.
핵심 책임: 재-export만 수행 — 로직·상태·부작용 없음.
주요 협력자:
  - error_code.BaseErrorCode: 모든 에러코드의 기반 계약.
  - app_exception.AppException: 도메인/애플리케이션이 던지는 공용 예외.
  - errorcode.*: 인증·대시보드·디바이스·인프라·모바일 등 영역별 에러코드 집합.
"""

# NOTE: 서브모듈 파일명이 error_code(BaseErrorCode 정의)와 errorcode(영역별 코드)로 갈려 있는데,
#       facade가 둘을 하나의 네임스페이스로 흡수해 이 명명 분기를 소비자에게 감춘다.
from app.common.error.error_code import BaseErrorCode
from app.common.error.app_exception import AppException
from app.common.error.errorcode import (
    AuthErrorCode,
    DashboardErrorCode,
    DeviceErrorCode,
    InfraErrorCode,
    MobileErrorCode,
)

# __all__: `from app.common.error import *` 시 노출 표면을 명시적으로 고정 —
#          facade가 보증하는 공개 계약의 경계다.
__all__ = [
    "BaseErrorCode",
    "AppException",
    "AuthErrorCode",
    "DashboardErrorCode",
    "DeviceErrorCode",
    "InfraErrorCode",
    "MobileErrorCode",
]
