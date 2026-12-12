# Chapter 05 可复现评测集使用指南

本目录包含面向 Compass Agent Runtime 双 P0 稳定性改进的可复现评测集（8 用例：6 个在线真实 E2E + 2 个隔离 PostgreSQL 与运行时行为探针，零源码字符串检查）。

## 1. 环境变量配置

| 变量名 | 是否必填 | 说明 |
|---|---|---|
| `COMPASS_EVAL_PASSWORD` | 必填（E01–E06） | 本地 Compass 登录密码（禁止硬编码写入仓库） |
| `COMPASS_EVAL_PG_ADMIN_DSN` | 必填（E07 真实 PG 探针） | 本地 PostgreSQL 管理连接串，例如 `postgresql://compass:compass_local_only@127.0.0.1:55432/compass_retail`（探针会创建并自动销毁临时隔离 schema 与只读角色，不污染业务表） |
| `COMPASS_EVAL_USER` | 可选 | 默认 `local.admin` |
| `COMPASS_EVAL_WEB_URL` | 可选 | 默认 `http://127.0.0.1:8100` |
| `COMPASS_EVAL_TENANT_ID` | 可选 | 覆盖 `cases.json` 中的 `scope.tenantId` |
| `COMPASS_EVAL_WORKSPACE_ID` | 可选 | 覆盖 `cases.json` 中的 `scope.workspaceId` |
| `COMPASS_EVAL_PROVIDER_ID` | 可选 | 覆盖 `cases.json` 中的 `scope.providerId` |

## 2. 复现步骤（固定提交 SHA 对比）

### 2.1 在基线 `lesson-23-checkpoint-20261122`（`98bda8b`）运行基线评测

推荐使用独立的 `git worktree` 检出纯净 `98bda8b` 基线代码，避免污染当前分支工作区，并从改进分支复用同一份评测脚本与用例清单：

```bash
# 1. 创建纯净基线 worktree
git worktree add ../compass-baseline lesson-23-checkpoint-20261122

# 2. 启动指向基线代码的 Compass Agent/Web 服务后，运行同一评测脚本（--repo-root 指向基线 worktree）
COMPASS_EVAL_PASSWORD="<your-local-password>" \
COMPASS_EVAL_PG_ADMIN_DSN="postgresql://compass:compass_local_only@127.0.0.1:55432/compass_retail" \
  uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
    --label baseline \
    --repo-root ../compass-baseline \
    --allow-failures
```

### 2.2 在已提交的洁净 `homework/chapter-05` SHA 运行改进版评测

```bash
# 确保代码已提交且 apps/agent/src 工作区洁净，并重启 Compass 服务加载最新代码
COMPASS_EVAL_PASSWORD="<your-local-password>" \
COMPASS_EVAL_PG_ADMIN_DSN="postgresql://compass:compass_local_only@127.0.0.1:55432/compass_retail" \
  uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
    --label improved
# 默认开启严格失败门禁：任意用例失败将返回非零退出码（exit 1）
```

### 2.3 生成对比报告并执行回归门禁

```bash
uv run --locked --package compass-agent python evals/chapter-05/run_eval.py \
  --compare evals/chapter-05/results/baseline.json evals/chapter-05/results/improved.json \
  --out evals/chapter-05/results/comparison.md \
  --strict-regression
```
