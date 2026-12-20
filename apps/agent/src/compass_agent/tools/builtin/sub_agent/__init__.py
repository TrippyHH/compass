"""One prompt starts an isolated child Agent."""

from pydantic import Field, model_validator

from compass_agent.goal.contracts import DelegationTask
from compass_agent.prompt_assets import tool_text
from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import ToolSpec

NAME = "sub_agent"


class SubAgentInput(RunContractModel):
    prompt: str | None = Field(default=None, min_length=1, max_length=8000, pattern=r"\S")
    tasks: list[DelegationTask] | None = Field(default=None, min_length=1, max_length=4)

    @model_validator(mode="after")
    def one_mode(self):
        if (self.prompt is None) == (self.tasks is None):
            raise ValueError("provide prompt or tasks")
        if self.tasks and len({t.name for t in self.tasks}) != len(self.tasks):
            raise ValueError("duplicate task names")
        return self


def definition(_context):
    return ToolDefinition(
        function=ToolFunction(
            name=NAME,
            description=(tool_text("sub_agent")),
            parameters=SubAgentInput.model_json_schema(),
        )
    )


SPEC = ToolSpec(
    NAME, "builtin", "workflow", definition, lambda context: context.workflow, orchestrates=True
)
