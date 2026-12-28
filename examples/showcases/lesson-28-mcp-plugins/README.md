# 第 28 课演练

在仓库根目录运行。使用自己的本机练习库，先完成 Agent 的 0022 迁移。将当前终端的 `DATABASE_URL` 指向该库的 Agent 运行角色，避免把实验条目写入其他人的工作区。演练脚本不会随 Agent wheel 分发。

## 准备服务

```powershell
uv run --locked python examples/showcases/lesson-28-mcp-plugins/mock_internal_mcp_server.py
```

默认仅监听本机 8128 端口。启动前可通过环境变量 `L28_RETAIL_TOKEN` 设置临时个人令牌。零售端开启 Bearer 认证后，标准日历仍免认证。另开终端，任选一个预置或分别登记。重复执行不会重复创建或自动恢复已下架的条目。

```powershell
uv run --locked python examples/showcases/lesson-28-mcp-plugins/seed_presets.py
uv run --locked python examples/showcases/lesson-28-mcp-plugins/seed_presets.py --cloud
```

第一个命令登记本机标准日历，第二个登记 Microsoft Learn 公共文档服务。只有实际接入时才会发起握手。公网演练仅使用公开查询，勿传业务资料和凭据。若代理使用保留网段模拟 DNS，请在可直接解析公网地址的环境运行，保持出站检查开启。

## 从提问观察工具装配

1. 在「插件 → 全部插件」接入预置。使用「自定义 MCP 接入」添加 `http://127.0.0.1:8128/mcp`，名称填「公司零售」。点击「测试连通并质检」，选择工具，保存并保留按需加载。默认未知工具需要审批，仅在确认只读后可设置自动执行。
2. 在「分析」直接问「查询公司大促起始日，再用标准日历判断当天是星期几」。可改问「检索 Azure Functions 公开文档，再查询公司零售大促日期」。有待审批卡片时核对调用内容后再批准。
3. 在执行过程看检索摘要和远端短名。在「我的运行轨迹」展开工具组装决策，比较首轮与后续的前缀指纹、激活数和声明节省率。
4. 停止演练服务后加 `--scale-demo` 重启，零售工具由 2 个增加至 26 个。刷新探测并重新勾选，确认工具与执行策略再保存。开启两个独立端口可复现 52 个外部工具。结束时删除个人连接，管理员可在「上架审核」下架预置。
