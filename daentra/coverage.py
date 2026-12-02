import base64
import binascii
import gzip
import hashlib
import json
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from .contracts import Coverage

MAX_ARTIFACT = 100 * 1024 * 1024


def canonical(document):
    return json.dumps(document, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def digest_of(content):
    return hashlib.sha256(content).hexdigest()


class Inventory:
    def __init__(self, coverage):
        self.coverage = coverage
        self.sites = {site.id: site for site in coverage.sites}
        self.stride = (len(coverage.origins) + 7) // 8
        self.universe = (1 << len(coverage.origins)) - 1
        self.known = self.universe
        if coverage.known_origins is not None:
            self.known = self._decode(coverage.known_origins, 1)[0]
        self.profiles = {
            (profile.date, profile.site): self._decode(profile.masks, coverage.grid.bins)
            for profile in coverage.profiles
        }

    def _decode(self, encoded, bins):
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Invalid routing mask encoding") from exc
        if len(raw) != bins * self.stride:
            raise ValueError("Routing mask length does not match the time grid and origin count")
        decoded = tuple(
            int.from_bytes(raw[offset:offset + self.stride], "little")
            for offset in range(0, len(raw), self.stride)
        )
        if any(mask & ~self.universe for mask in decoded):
            raise ValueError("A routing mask refers to an unknown origin index")
        return decoded

    def weights(self, weighting):
        weights = [getattr(origin, weighting) for origin in self.coverage.origins]
        if any(weight is None for weight in weights):
            raise ValueError(f"Household estimates for {weighting} are unavailable")
        return weights

    def mask(self, shift):
        grid = self.coverage.grid
        if (shift.start < grid.start or shift.end > grid.end
                or (shift.start - grid.start) % grid.step or (shift.end - grid.start) % grid.step):
            raise ValueError(f"Shift {shift.key} falls outside the supported time grid")
        first = shift.start + grid.first_check_in_offset
        last = shift.end - grid.last_check_in_buffer
        if first > last:
            raise ValueError(f"Shift {shift.key} has no valid check-in times")
        profile = self.profiles.get((shift.date, shift.site))
        if profile is None:
            raise ValueError(f"Routing coverage unavailable for {shift.site} on {shift.date}")
        mask = 0
        for minute in range(first, last + 1, grid.step):
            mask |= profile[(minute - grid.start) // grid.step]
        return mask & self.known


def bit_indices(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


class Artifacts:
    def __init__(self, directory):
        self.directory = directory
        self.load = lru_cache(maxsize=4)(self._load)

    def put(self, coverage):
        Inventory(coverage)
        raw = canonical(coverage.model_dump(mode="json"))
        if len(raw) > MAX_ARTIFACT:
            raise ValueError("Coverage exceeds the supported artifact size")
        digest = digest_of(raw)
        self._write(digest, gzip.compress(raw, mtime=0))
        return digest

    def _write(self, digest, content):
        self.directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        try:
            temporary.replace(self.directory / f"{digest}.json.gz")
        finally:
            temporary.unlink(missing_ok=True)

    def _open(self, digest):
        return (self.directory / f"{digest}.json.gz").open("rb")

    def _load(self, digest):
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("Invalid coverage digest")
        with self._open(digest) as origin, gzip.GzipFile(fileobj=origin) as stream:
            raw = stream.read(MAX_ARTIFACT + 1)
        if len(raw) > MAX_ARTIFACT or digest_of(raw) != digest:
            raise ValueError("Coverage artifact failed integrity verification")
        return Inventory(Coverage.model_validate_json(raw))


class S3Artifacts(Artifacts):
    def __init__(self, bucket, prefix, client=None):
        super().__init__(None)
        if client is None:
            import boto3
            client = boto3.client("s3")
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")

    def key(self, digest):
        return f"{self.prefix}/{digest}.json.gz" if self.prefix else f"{digest}.json.gz"

    def _write(self, digest, content):
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(Bucket=self.bucket, Key=self.key(digest), Body=content,
                                   ContentType="application/gzip", IfNoneMatch="*")
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise OSError("Failed to publish coverage to object storage") from exc

    def _open(self, digest):
        from botocore.exceptions import ClientError

        try:
            return closing(self.client.get_object(Bucket=self.bucket, Key=self.key(digest))["Body"])
        except ClientError as exc:
            raise OSError("Failed to read coverage from object storage") from exc
