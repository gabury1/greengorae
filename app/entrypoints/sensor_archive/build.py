"""센서 보관 조립 — DB 쪽 포트 · 저장소 포트 · usecase 를 잇는다.

앱의 조립기(container)를 거치지 않는다. 보관 작업은 hypertable 하나와 버킷 하나만 쓰므로 앱의 객체
그래프를 통째로 올릴 까닭이 없다. DB 에는 아직 붙지 않는다(연결은 첫 호출 때 연다).
"""

from datetime import timedelta
from functools import partial

import psycopg

from app.common.config import Settings
from app.core.adapters.outbound.archive.postgres_sensor_chunk_store import PostgresSensorChunkStore
from app.core.adapters.outbound.archive.s3_object_archive import S3ObjectArchive, make_s3_client
from app.core.application.ops.archive_sensor_readings_usecase import ArchiveSensorReadingsUsecase


def build(settings: Settings) -> ArchiveSensorReadingsUsecase:
    """보관 usecase 한 벌을 조립한다.

    Args:
        settings: 프로세스 설정. `database_url` 의 SQLAlchemy 드라이버 표기(`+psycopg`)는 떼고 쓴다.
    """
    dsn = settings.database_url.replace("+psycopg", "", 1)
    client = make_s3_client(endpoint_url=settings.s3_endpoint_url, region=settings.aws_region)
    return ArchiveSensorReadingsUsecase(
        PostgresSensorChunkStore(partial(psycopg.connect, dsn)),
        S3ObjectArchive(client=client, bucket=settings.sensor_archive_bucket),
        retention=timedelta(days=settings.sensor_archive_retention_days),
    )
