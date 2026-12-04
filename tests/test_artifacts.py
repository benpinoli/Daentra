import io
from pathlib import Path

import pytest

from daentra.coverage import Artifacts, S3Artifacts
from daentra.denver import demo_fixture

FIXTURE = Path(__file__).parents[1] / "mobile-treatment-demo/dist/denver/denver.json"


def test_object_storage_round_trip(tmp_path):
    errors = pytest.importorskip("botocore.exceptions")
    coverage = demo_fixture(FIXTURE)
    local = Artifacts(tmp_path)
    digest = local.put(coverage)

    class Bucket:
        def __init__(self):
            self.object = None

        def put_object(self, **request):
            assert request["IfNoneMatch"] == "*"
            if self.object:
                raise errors.ClientError({"ResponseMetadata": {"HTTPStatusCode": 412}}, "PutObject")
            self.object = request["Body"]

        def get_object(self, **request):
            assert request == {"Bucket": "bucket", "Key": f"studies/{digest}.json.gz"}
            return {"Body": io.BytesIO(self.object)}

    bucket = Bucket()
    remote = S3Artifacts("bucket", "studies", bucket)
    assert remote.put(coverage) == digest
    assert remote.put(coverage) == digest
    assert remote.load(digest).coverage == local.load(digest).coverage
