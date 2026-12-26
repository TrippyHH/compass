"""控制工具只在对应执行路径生效。"""

from compass_agent.tools.catalog_contracts import ToolSpec

SPEC = ToolSpec("report_to_parent", "builtin", "report_to_parent", lambda _: None, lambda _: True)
