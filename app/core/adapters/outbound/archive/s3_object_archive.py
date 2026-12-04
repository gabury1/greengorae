"""S3 호환 저장소로 `ObjectArchive` 포트를 구현하는 어댑터. boto3 호출 둘을 포트 모양으로 감싼다."""

import boto3
from botocore.config import Config

from app.core.ports.external.object_archive import ObjectArchive

# SeaweedFS 같은 자체 호스팅 저장소는 버킷을 호스트 이름이 아니라 경로로 부른다. 실제 S3 도 경로 방식을 받는다.
_PATH_STYLE = {"addressing_style": "path"}


def make_s3_client(*, endpoint_url: str, region: str):
    """boto3 `s3` 클라이언트를 만든다. `endpoint_url` 이 비면 실제 AWS S3 다.

    자격 증명은 기본 체인(환경 변수 · EC2 · 람다 역할)을 탄다. 주소가 있을 때만 경로 방식으로 부른다 —
    실제 S3 는 기본(가상 호스트) 방식이 맞다.

    Args:
        endpoint_url: SeaweedFS 등 S3 호환 주소. 비면 실제 S3.
        region: 버킷 리전. 자체 호스팅 저장소는 값을 보지 않는다.
    """
    config = Config(s3=_PATH_STYLE) if endpoint_url else Config()
    return boto3.Session().client("s3", region_name=region, endpoint_url=endpoint_url or None, config=config)


class S3ObjectArchive(ObjectArchive):
    """버킷 하나에 묶인 S3 어댑터. boto3 가 던지는 예외는 번역하지 않고 그대로 올린다."""

    def __init__(self, *, client, bucket: str):
        self.client = client
        self.bucket = bucket

    def put(self, key: str, body: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType="application/gzip")

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
