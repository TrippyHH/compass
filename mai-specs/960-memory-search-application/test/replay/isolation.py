"""Install test-only arm selection in a dedicated, single-group Agent process."""

from contextlib import ExitStack, contextmanager
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID

READS = frozenset({"memory_search", "memory_get"})


def curated_loader(plan, group, fixtures, owner, request_for_run, render):
    """Only accept the prepared records for this actor and exact request, in oracle order."""
    if group not in ("OD", "ND"):
        raise ValueError("Curated preloads belong to D only")
    keys = {plan.request_id(group, k): task["oracle"] for k, task in plan.tasks(group).items()}

    async def curated(store, trusted, run_id, as_of, **_):
        if (
            str(trusted.actor_user_id) != str(owner)
            or str(trusted.scope.tenant_id) != str(plan.scope["tenantId"])
            or str(trusted.scope.workspace_id) != str(plan.scope["workspaceId"])
        ):
            raise PermissionError("Wrong owner or evaluation scope")
        allowed = keys[UUID(str(request_for_run(run_id)))]
        if plan.excluded.intersection(allowed):
            raise PermissionError("Foreign record in curated preload")
        items = [fixtures[k] for k in allowed]
        result = render({"active_business_context": items}, [], as_of)
        actual = result.trace["sections"]["active_business_context"]["ids"]
        if list(map(str, actual)) != [str(i["id"]) for i in items]:
            raise ValueError("Curated material was omitted by the preload budget")
        result.trace.update(sources={"memory": "ok", "recent": "skipped"})
        return result

    return curated


def check_environment(settings, group, provider_id):
    db = urlsplit(settings.database_url).path
    if not db.startswith("/compass_agent_test_"):
        raise RuntimeError("An isolated Agent test database is required")
    routing = (
        settings.compass_routing_flash_provider_id,
        settings.compass_routing_pro_provider_id,
        settings.compass_routing_jev_provider_id,
    )
    if any(v is not None and str(v) != str(provider_id) for v in routing):
        raise RuntimeError("Unexpected generation provider")
    if settings.compass_memory_async_extract_enabled:
        raise RuntimeError("Disable automatic memory extraction for all arms")
    if settings.compass_memory_enabled != (group[-1] != "A"):
        raise RuntimeError("Memory enablement does not match the arm")
    timeout = {"O": 250, "N": 1500}[group[0]]
    if settings.compass_memory_embed_search_timeout_ms != timeout:
        raise RuntimeError("Unexpected online embedding budget")


@contextmanager
def isolated(plan, group, *, fixtures=None, owner=None, request_for_run=None):
    from compass_agent.context_runtime import memory_provider
    from compass_agent.memory.client import MemoryServiceClient
    from compass_agent.memory.recent_prompts import RecentPrompts
    from compass_agent.promptops import template
    from compass_agent.settings import get_settings
    from compass_agent.tools import catalog

    plan.tasks(group)
    check_environment(get_settings(), group, plan.provider_id)
    arm = group[-1]
    original = catalog.selected
    render = template.render

    def selected(context):
        return tuple(spec for spec in original(context) if spec.name not in READS)

    def without_reads(path, body, variables):
        if path == "shared/fragments/memory-policy.md":
            body = "\n\n".join(
                p for p in body.split("\n\n") if not any(name in p for name in READS)
            )
        return render(path, body, variables)

    async def reject(*args, **kwargs):
        raise PermissionError("A write or disabled read was attempted in this arm")

    with ExitStack() as stack:
        stack.enter_context(patch.object(RecentPrompts, "read", lambda *args, **kw: []))
        for method in ("save", "write_candidate", "forget"):
            stack.enter_context(patch.object(MemoryServiceClient, method, reject))
        if arm == "A":
            stack.enter_context(patch.object(MemoryServiceClient, "_request", reject))
        if arm in ("B", "D"):
            stack.enter_context(patch.object(catalog, "selected", selected))
            if group[0] == "O":
                stack.enter_context(patch.object(template, "render", without_reads))
        if arm == "D":
            if not fixtures or not owner or not request_for_run:
                raise ValueError("D needs preverified fixtures, owner and run resolver")
            loader = curated_loader(
                plan, group, fixtures, owner, request_for_run, memory_provider.render_preload
            )
            stack.enter_context(patch.object(memory_provider, "load_preload", loader))
        yield
