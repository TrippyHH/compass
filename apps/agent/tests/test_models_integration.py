"""Runtime/configuration acceptance against an explicitly selected PostgreSQL database."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from compass_agent.models.entities import ModelCall, ModelChange, Provider
from compass_agent.models.errors import ModelError
from compass_agent.models.repository import ModelRepository
from compass_agent.models.secrets import SecretStore
from compass_agent.models.service import ModelService, create_runtime
from compass_agent.schemas import ProviderPatch, TenantScope
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from .provider_fixture import ProviderFixture
from .test_models import CHAT, MANAGE, ORIGINS, TEST, create, generate, invoke


@pytest.fixture
def system():
    url = os.environ.get("AGENT_TEST_DATABASE_URL", "")
    key = os.environ.get("COMPASS_MODEL_ENCRYPTION_KEY", "")
    if not url or not key or not urlsplit(url).path.startswith("/compass_agent_test_"):
        pytest.fail("Explicit dedicated AGENT_TEST_DATABASE_URL and encryption key required")
    engine = create_engine(
        url.replace("postgresql://", "postgresql+psycopg://"), pool_pre_ping=True
    )
    repository = ModelRepository(engine, SecretStore(key), ORIGINS)
    fixture = ProviderFixture()
    yield (
        repository,
        fixture,
        ModelService(repository, create_runtime(repository.secrets, fixture.transport)),
    )
    engine.dispose()


def unique_create(repository, **kwargs):
    return create(repository, alias="PG " + uuid4().hex, **kwargs)


def concurrent(actions):
    barrier = Barrier(len(actions))

    def run(action):
        barrier.wait(timeout=5)
        try:
            return action()
        except ModelError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_create_change_and_call_are_atomic_in_real_postgres(system):
    repo, upstream, service = system
    body, saved = unique_create(repo)
    assert repo.save(body, MANAGE) == saved
    result = asyncio.run(
        invoke(service, saved.provider_id, generate("synthetic business input"), CHAT)
    )
    assert result.status == "completed" and len(upstream.requests) == 1
    assert repo.call(result.call_id, CHAT).status == "completed"
    with Session(repo.engine) as session:
        row = session.get(Provider, saved.provider_id)
        change = session.get(ModelChange, body.operation_id)
        call = session.get(ModelCall, result.call_id)
        assert row is not None and change is not None and call is not None
        assert row.api_key_ciphertext != body.api_key and body.api_key not in row.api_key_ciphertext
        assert isinstance(CHAT.scope, TenantScope)
        assert call.tenant_id == CHAT.scope.tenant_id
        assert call.config_version == row.version and call.status == "completed"
        assert "synthetic business input" not in str(call.__dict__)
    repo.save(
        ProviderPatch(operation_id=uuid4(), expected_version=1, chat_visible=False),
        MANAGE,
        saved.provider_id,
    )
    with pytest.raises(ModelError, match="model_unavailable"):
        repo.begin(uuid4(), saved.provider_id, generate(), CHAT)
    assert all(x.id != saved.provider_id for x in repo.available().items)


def test_concurrent_operation_replay_and_optimistic_conflicts(system):
    repo, _, _ = system
    body, saved = unique_create(repo)
    command = ProviderPatch(
        operation_id=uuid4(), expected_version=1, alias="PG renamed " + uuid4().hex
    )
    outputs = concurrent([lambda: repo.save(command, MANAGE, saved.provider_id)] * 2)
    assert outputs[0] == outputs[1]
    assert repo.get(saved.provider_id).version == 2
    edits = [
        ProviderPatch(operation_id=uuid4(), expected_version=2, enabled=value)
        for value in (True, False)
    ]
    outputs = concurrent(
        [lambda cmd=cmd: repo.save(cmd, MANAGE, saved.provider_id) for cmd in edits]
    )
    assert sum(value == "version_conflict" for value in outputs) == 1
    with Session(repo.engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(ModelChange)
                .where(ModelChange.provider_id == saved.provider_id)
            )
            == 3
        )
    # New create: both transactions may observe the operation as absent before the unique insert.
    new = body.model_copy(update={"operation_id": uuid4(), "alias": "PG racing " + uuid4().hex})
    outputs = concurrent([lambda: repo.save(new, MANAGE)] * 2)
    assert outputs[0] == outputs[1]


def test_call_id_race_creates_one_record_and_scope_is_enforced(system):
    repo, _, _ = system
    _, saved = unique_create(repo)
    call_id = uuid4()
    results = concurrent([lambda: repo.begin(call_id, saved.provider_id, generate(), TEST)] * 2)
    assert sum(result == "call_already_exists" for result in results) == 1
    assert repo.call(call_id, TEST).status == "running"
    with pytest.raises(ModelError, match="not_found"):
        repo.call(call_id, CHAT)
    with Session(repo.engine) as session:
        assert (
            session.scalar(
                select(func.count()).select_from(ModelCall).where(ModelCall.call_id == call_id)
            )
            == 1
        )


def test_v2_prepare_cancel_retains_terminal_metadata_in_postgres(system):
    from .test_model_lifecycle import check_cancel_after_prepare_commit

    check_cancel_after_prepare_commit(system)


def test_v2_terminal_update_is_idempotent_and_rejects_conflicts_in_postgres(system):
    from .test_model_lifecycle import check_finish_idempotency

    check_finish_idempotency(system)
