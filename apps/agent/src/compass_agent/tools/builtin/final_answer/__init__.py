"""控制工具只在对应执行路径生效。"""

from compass_agent.tools.catalog_contracts import ToolSpec

SPEC = ToolSpec("final_answer", "builtin", "final_answer", lambda _: None, lambda _: True)
