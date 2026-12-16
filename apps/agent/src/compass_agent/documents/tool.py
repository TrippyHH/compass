"""Common registration for the two read-only document capabilities."""

from pydantic import ValidationError

from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import CatalogContext, ToolSpec
from compass_agent.tools.contracts import InProcessBinding, RegisteredTool, ToolPolicy, ToolRejected
from compass_agent.tools.registry import bounded_payload, parse_arguments


def document_spec(name, operation, description, schema):
    def definition(_context):
        return ToolDefinition(
            function=ToolFunction(
                name=name, description=description, parameters=schema.model_json_schema()
            )
        )

    def parse(raw):
        try:
            return schema.model_validate(parse_arguments(raw)).model_dump(exclude_none=True)
        except ValidationError:
            raise ToolRejected("invalid_parameters") from None

    def register(context: CatalogContext):
        tools = context.documents
        assert tools is not None

        async def invoke(args, ctx):
            return await tools.invoke(operation, args, ctx)

        return RegisteredTool(
            name,
            definition(context),
            ToolPolicy(),
            InProcessBinding(invoke),
            parse,
            lambda _, ctx: ctx.require_running(),
            bounded_payload,
            parallel_safe=True,
        )

    return ToolSpec(
        name,
        "business",
        "documents",
        definition,
        lambda context: context.documents is not None,
        parallel_safe=True,
        context_factory=register,
    )
