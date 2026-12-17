# 第 16 课 · 核心代码路径

[返回技术方案](TECH_DESIGN.md)

## 入口与执行

```text Runtime 调用入口
Run API → RunRegistry.register(owner, lifetime_s)
  → AgentExecutor.run(command, context, control, emit)
    → ControlledRun：ExecutionPlan、Verifier、AutonomyBudget、StopPolicy
    → RoutingService.select_route(...) 和逐轮模型调用
    → AgentExecutor._controlled_actions(...) 或普通工具分支
    → RunControl.commit(candidate)
```

## 约束合并

```python 每次运行的轮次与计划约束
plan_prefix = plan_request(command.question)
explicit_plan = plan_prefix is not None or command.constraints.plan == "required"
step_limit = min(self.autonomy_limits.steps, command.constraints.max_steps)
```

运行入口、工具分发和独立核验分别可从 `run_api.py`、`runtime/executor.py`、`runtime/controlled_run.py` 和 `runtime/verifier.py` 跟读。
