# 이 디바이스 값객체들은 domain/models/device.py 로 승격됨(데이터=도메인, 포트=계약 원칙).
# 기존 소비자(`from app.core.ports.models import Command` 등)가 그대로 동작하도록
# 여기서 재수출(re-export)만 한다. 신규 코드는 domain.models.device.values 에서 직접 import 권장.
from app.core.domain.models.device.values.command import (
    Command as Command,
    CommandEnvelope as CommandEnvelope,
)
from app.core.domain.models.device.values.sensor_report import SensorReport as SensorReport
