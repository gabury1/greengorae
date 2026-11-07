"""`Bucket` — 매장 목록을 `buckets` 몫으로 나눈 것 중 `k` 번째. 범위를 벗어난 몫은 만들지 않는다."""

import pytest

from app.core.ports.repositories.store_repository import Bucket


@pytest.mark.parametrize(("k", "buckets"), [(0, 1), (2, 3)])
def test_a_share_within_range_is_made(k, buckets):
    assert Bucket(k=k, buckets=buckets) == Bucket(k=k, buckets=buckets)


@pytest.mark.parametrize(("k", "buckets"), [(0, 0), (-1, 2), (2, 2)])
def test_a_share_out_of_range_is_refused(k, buckets):
    with pytest.raises(ValueError):
        Bucket(k=k, buckets=buckets)
