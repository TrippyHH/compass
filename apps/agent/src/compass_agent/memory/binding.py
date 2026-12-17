"""Pin only complete, compatible published memory toolsets at Run acceptance."""

import json

from compass_agent.promptops.reader import PromptReader

_BASE = frozenset(
    {
        "shared/fragments/memory-policy.md",
        "tools/memory_save.json",
        "tools/memory_search.json",
        "tools/memory_forget.json",
    }
)
_V2 = _BASE | {"tools/memory_get.json", "shared/fragments/memory-extension.md"}
APPLICATION_PATH = "shared/fragments/memory-application.md"
POLICY_ASSETS = _V2 | {APPLICATION_PATH, "support/routing/instructions.json"}
POLICY_CHANGES = POLICY_ASSETS - {"shared/fragments/memory-extension.md"}


def published_memory_version(tx, generation, paths):
    if not _BASE <= paths:
        return None
    (asset,) = PromptReader.load_exact(tx, generation, ["tools/memory_search.json"])
    parameters = json.loads(asset.body)["function"]["parameters"]["properties"]
    if "memory_type" in parameters:
        return 1
    if "memory_types" in parameters and _V2 <= paths:
        return 2
    return None


def pin_memory(tx, binding, paths, *, ordinary_chat: bool, extension: bool) -> None:
    """New Runs opt into policies only with intact assets in one immutable generation."""
    version = published_memory_version(tx, binding["generation"], paths)
    if version is None:
        return
    binding["memoryVersion"] = version
    if version != 2:
        return
    binding["memoryExtension"] = extension
    if ordinary_chat and POLICY_ASSETS <= paths:
        from compass_agent.context_runtime.pipeline import exact

        exact(tx, binding, sorted(POLICY_ASSETS))
        binding["memoryReadPolicy"] = 1
        binding["memoryWritePolicy"] = 1
