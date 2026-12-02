import hashlib
import secrets
import time
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    and_,
    create_engine,
    event,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from .contracts import Program
from .coverage import canonical, digest_of
from .optimizer import SOLVER_VERSION

schema = MetaData()
tokens = Table(
    "tokens", schema, Column("digest", String(64), primary_key=True),
    Column("tenant", String(80), nullable=False), Column("role", String(12), nullable=False),
    Column("subject", String(160), nullable=False),
)
programs = Table(
    "programs", schema, Column("tenant", String(80), primary_key=True), Column("id", String(80), primary_key=True),
    Column("revision", Integer, nullable=False), Column("config", JSON, nullable=False),
)
program_revisions = Table(
    "program_revisions", schema,
    Column("tenant", String(80), primary_key=True), Column("program_id", String(80), primary_key=True),
    Column("revision", Integer, primary_key=True), Column("config", JSON, nullable=False),
    Column("created", Float, nullable=False),
)
runs = Table(
    "runs", schema, Column("id", String(32), primary_key=True),
    Column("tenant", String(80), nullable=False), Column("program_id", String(80), nullable=False),
    Column("program_revision", Integer, nullable=False), Column("config", JSON, nullable=False),
    Column("scenario", JSON, nullable=False), Column("manifest", JSON, nullable=False),
    Column("request_key", String(80)), Column("scenario_digest", String(64), nullable=False),
    Column("state", String(16), nullable=False), Column("created", Float, nullable=False),
    Column("claim", String(32)), Column("expires", Float), Column("attempts", Integer, nullable=False),
    Column("result", JSON), Column("error", String(300)),
    UniqueConstraint("tenant", "program_id", "request_key"),
)
Index("ix_runs_queue", runs.c.state, runs.c.created)
Index("ix_runs_program", runs.c.tenant, runs.c.program_id, runs.c.created)
approvals = Table(
    "approvals", schema, Column("run_id", String(32), ForeignKey("runs.id"), primary_key=True),
    Column("tenant", String(80), nullable=False), Column("schedule_digest", String(64), nullable=False),
    Column("approved", Float, nullable=False),
    Column("approved_by", String(160), nullable=False),
)
LEASE_SECONDS = 300
MAX_ATTEMPTS = 3


class Conflict(ValueError):
    pass


class Database:
    def __init__(self, url):
        self.engine = create_engine(url, pool_pre_ping=True)
        self.sqlite = self.engine.dialect.name == "sqlite"
        if self.sqlite:
            @event.listens_for(self.engine, "connect")
            def configure(dbapi, _):
                dbapi.execute("PRAGMA foreign_keys=ON")
                dbapi.execute("PRAGMA busy_timeout=10000")

    def initialize(self):
        with self.write() as conn:
            if not self.sqlite:
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(61243317)")
            schema.create_all(conn)

    @contextmanager
    def write(self):
        with self.engine.begin() as conn:
            if self.sqlite:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            yield conn

    def create_token(self, tenant, role, token=None, subject=None):
        if role not in {"viewer", "planner", "admin"}:
            raise ValueError("Unknown account role")
        token = token or secrets.token_urlsafe(32)
        if len(token) < 32 or len(token) > 256 or not token.isascii() or any(char.isspace() for char in token):
            raise ValueError("Tokens must use 32 to 256 non-whitespace ASCII characters")
        subject = subject or f"{role}-{token_digest(token)[:8]}"
        with self.write() as conn:
            existing = conn.execute(select(tokens).where(tokens.c.digest == token_digest(token))).mappings().first()
            if existing:
                if (existing["tenant"], existing["role"], existing["subject"]) != (tenant, role, subject):
                    raise Conflict("This token is already assigned")
            else:
                conn.execute(tokens.insert().values(digest=token_digest(token), tenant=tenant, role=role, subject=subject))
        return token

    def revoke_token(self, token):
        with self.write() as conn:
            return conn.execute(tokens.delete().where(tokens.c.digest == token_digest(token))).rowcount == 1

    def principal(self, token):
        if len(token) < 32 or len(token) > 256 or not token.isascii():
            return None
        with self.engine.connect() as conn:
            return conn.execute(select(tokens.c.tenant, tokens.c.role, tokens.c.subject).where(
                tokens.c.digest == token_digest(token))).mappings().first()

    def put_program(self, tenant, program_id, config, expected):
        where = and_(programs.c.tenant == tenant, programs.c.id == program_id)
        payload = config.model_dump(mode="json")
        try:
            with self.write() as conn:
                row = conn.execute(select(programs).where(where).with_for_update()).mappings().first()
                if row:
                    if expected != row["revision"]:
                        raise Conflict("Program revision has changed")
                    if payload == row["config"]:
                        return row["revision"]
                    revision = expected + 1
                    conn.execute(update(programs).where(where).values(revision=revision, config=payload))
                else:
                    if expected != 0:
                        raise Conflict("Set expected revision to zero for a new program")
                    revision = 1
                    conn.execute(programs.insert().values(tenant=tenant, id=program_id, revision=revision, config=payload))
                conn.execute(program_revisions.insert().values(
                    tenant=tenant, program_id=program_id, revision=revision, config=payload, created=time.time()))
                return revision
        except IntegrityError as exc:
            raise Conflict("Program already exists") from exc

    def get_program(self, tenant, program_id):
        with self.engine.connect() as conn:
            return conn.execute(select(programs).where(
                programs.c.tenant == tenant, programs.c.id == program_id)).mappings().first()

    def list_programs(self, tenant):
        with self.engine.connect() as conn:
            return conn.execute(select(programs).where(programs.c.tenant == tenant)
                                .order_by(programs.c.id)).mappings().all()

    def submit(self, tenant, program_id, revision, program, scenario, request_key=None):
        config, parameters = program.model_dump(mode="json"), scenario.model_dump(mode="json")
        payload_digest = digest_of(canonical({"revision": revision, "scenario": parameters}))
        values = {
            "id": uuid4().hex, "tenant": tenant, "program_id": program_id, "program_revision": revision,
            "config": config, "scenario": parameters,
            "manifest": {"coverage_sha256": program.coverage, "program_sha256": digest_of(canonical(config)),
                         "scenario_sha256": digest_of(canonical(parameters)), "solver_model": SOLVER_VERSION},
            "request_key": request_key, "scenario_digest": payload_digest,
            "state": "queued", "created": time.time(), "attempts": 0,
        }
        try:
            with self.write() as conn:
                conn.execute(runs.insert().values(**values))
        except IntegrityError:
            if request_key is None:
                raise
            with self.engine.connect() as conn:
                previous = conn.execute(select(runs).where(
                    runs.c.tenant == tenant, runs.c.program_id == program_id,
                    runs.c.request_key == request_key)).mappings().first()
            if previous is None:
                raise
            if previous["scenario_digest"] != payload_digest:
                raise Conflict("Idempotency key is already associated with different inputs")
            return previous["id"]
        return values["id"]

    def get_run(self, tenant, program_id, run_id):
        with self.engine.connect() as conn:
            return conn.execute(select(runs).where(
                runs.c.tenant == tenant, runs.c.program_id == program_id, runs.c.id == run_id)).mappings().first()

    def list_runs(self, tenant, program_id, limit=20):
        fields = [runs.c.id, runs.c.state, runs.c.created, runs.c.program_revision]
        with self.engine.connect() as conn:
            return conn.execute(select(*fields).where(runs.c.tenant == tenant, runs.c.program_id == program_id)
                                .order_by(runs.c.created.desc(), runs.c.id).limit(limit)).mappings().all()

    def claim(self, now=None):
        now = time.time() if now is None else now
        expired = and_(runs.c.state == "running", runs.c.expires <= now)
        with self.write() as conn:
            conn.execute(update(runs).where(expired, runs.c.attempts >= MAX_ATTEMPTS).values(
                state="failed", error="Worker lease expired repeatedly", claim=None, expires=None))
            candidate = conn.execute(select(runs.c.id).where(or_(runs.c.state == "queued", expired))
                                     .order_by(runs.c.created, runs.c.id).limit(1)
                                     .with_for_update(skip_locked=True)).scalar_one_or_none()
            if candidate is None:
                return None
            return conn.execute(update(runs).where(runs.c.id == candidate).values(
                state="running", claim=uuid4().hex, expires=now + LEASE_SECONDS,
                attempts=runs.c.attempts + 1).returning(runs)).mappings().one()

    def finish(self, job, result=None, error=None, retry=False, now=None):
        now = time.time() if now is None else now
        if retry and job["attempts"] < MAX_ATTEMPTS:
            state, error = "queued", None
        elif error is not None:
            state = "failed"
        else:
            state = "finished"
        with self.write() as conn:
            return conn.execute(update(runs).where(
                runs.c.id == job["id"], runs.c.state == "running", runs.c.claim == job["claim"], runs.c.expires > now
            ).values(state=state, result=result, error=error, claim=None, expires=None)).rowcount == 1

    def get_approval(self, tenant, run_id):
        with self.engine.connect() as conn:
            return conn.execute(select(approvals).where(
                approvals.c.tenant == tenant, approvals.c.run_id == run_id)).mappings().first()

    def approve(self, job, schedule_digest, subject):
        if job["state"] != "finished" or "optimized" not in job["result"]:
            raise Conflict("The run has no feasible schedule to approve")
        expected = approval_digest(job)
        if expected != schedule_digest:
            raise Conflict("The submitted digest does not match this schedule")
        with self.write() as conn:
            revision = conn.execute(select(programs.c.revision).where(
                programs.c.tenant == job["tenant"], programs.c.id == job["program_id"])
                .with_for_update()).scalar_one_or_none()
            existing = conn.execute(select(approvals).where(approvals.c.run_id == job["id"])).mappings().first()
            if existing:
                return dict(existing)
            if revision != job["program_revision"]:
                raise Conflict("Run this scenario against the current program revision before approval")
            approved = {"run_id": job["id"], "tenant": job["tenant"], "schedule_digest": expected,
                        "approved": time.time(), "approved_by": subject}
            conn.execute(approvals.insert().values(**approved))
            return approved


def token_digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def approval_digest(job):
    return digest_of(canonical({
        "run": job["id"], "program_revision": job["program_revision"],
        "shifts": job["result"]["optimized"]["shifts"],
    }))


def program_from(row):
    return Program.model_validate(row["config"])
