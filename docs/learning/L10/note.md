# 第 10 课学习笔记：DataAgent 实战立项与初始架构脚手架

> **所属篇目**：第三篇·贯穿实战立项篇（把真实业务问题转化为可验证、可演进的企业级 Agent 项目）｜ **资料基线**：第 10 课讲义、Feature 999 产品 PRD 与技术方案、[ADR 0001](../../../docs/adr/0001-workspace.md)、[数据所有权与迁移规范](../../../docs/database-migrations.md)、Compass 初始脚手架（`v0.0.1`）及前置环境搭建指南\
> **预计阅读**：10～15 分钟 ｜ **一句话结论**：本课把贯穿整个《企业级Agent工程架构实战营》的实战项目 **Compass（行野运动集团零售经营分析 DataAgent）** 正式立项落盘——定清了**“自主优先 + 确定性护栏”的混合架构**、**TypeScript + Python 双语言四应用与独立数据库边界**，并搭好了能一键体检、建库、同步契约、跑通冒烟验证的 Monorepo 工程底座。

---

## 1. 一句话搞懂这节课（先看全景）

### 1.1 为什么非得做这节课？（行野运动集团的真实业务痛点与产品目标）

学完前两篇的 LLM 底层机理和 AI Coding 工程方法，很多工程师一进实战就急着打开 IDE 写第一个 `ReAct` 循环。但在企业里，**立项边界没划清、工程底座没打稳，后面每加一个功能都是灾难**。

整个实战营围绕一家虚构但高度还原真实零售复杂度的标杆企业——**行野运动集团**（借鉴迪卡侬式全渠道经营）来构建多租户经营分析产品 **Compass**：

- **企业业务盘子（课程业务设定）**：面向中国市场，旗下 3 个自有品牌（大众运动、专业跑步、户外），覆盖 7 个经营大区、约 80 个城市、约 240 家自营门店（标准店 + 奥莱店）和 8 个配送中心；涵盖运动鞋、服装、露营徒步、骑行、健身、球拍、水上冰雪、配件 8 个一级品类（背景设定历史累计约 8,000 个 SPU、60,000 个 SKU）；横跨**平台旗舰店**（天猫/京东/抖音）、**自有线上**（小程序/App）和**线下自营**三大渠道。同时另设两家小规模隔离租户，专门用来验证多租户数据不串味。
- **问题藏在关系里，而不是单个数字里**：
  - 比如一款“轻量跑鞋 R100”（1 个 SPU）对应 3 个颜色 × 9 个尺码 = 27 个 SKU，**“R100 总库存很多”和“R100 黑色 42 码严重缺货”可以同时成立**。
  - 再比如一笔全渠道订单可能是**“上海用户在小程序下单 → 苏州仓履约发货 → 杭州门店接收退货”**——销售归属、履约地点和退货地点必须分开记账，不能一退货就把原始销售归属改错。

面对这种跨订单、商品、库存、会员、广告、售后的复杂经营问题，传统做法会在三个地方立刻翻车：

1. **传统 BI 只答“固定题”，答不了“追问链”**：老板在经营会上问一句“本月大促销量涨了，为什么毛利和渠道贡献反而掉了？”这需要沿着“品类结构 → 折扣力度 → 投放费 → 售后退款成熟度 → 数据是否晚到”动态下钻，固定报表穷举不完，找分析师排期动辄三五天。
2. **通用对话助手（Chat Demo）“瞎猜口径、拿不出证据、还不敢连真系统”**：把表结构塞给通用 Chat，它可能把“支付 GMV”和“扣退款后的净销售额”混为一谈，甚至没检查报表是否到齐就把“数据晚到”当成“业绩暴跌”；更致命的是，老板不敢让一个没有权限隔离、没有审批防线的模型直接连生产库或改广告预算。
3. **玩具级单仓脚本一上企业需求就全线返工**：一开始为了省事把前端、后端、数据库、业务测试数据全揉在一锅里，前后端接口靠口头对齐，运行账号直接拿数据库管理员权限——做到第 15 课接长任务、第 22 课加指标权限、第 32 课加长期记忆时，只能推倒重写。

因此，Compass 立项时就定下了 **6 条可衡量的产品目标（PRD G-01～G-06）**：

| 目标方向     | 具体衡量标准（M0 起步，演进至 M5）                                          | 大白话理解                                                             |
| ------------ | --------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| **提效**     | 复杂经营问题从提出到可信结论的中位时长较人工降低 `≥ 50%` `[推断]`           | 不止“一句话查数”，而是自动跑完规划、查询、计算、验证闭环               |
| **可信**     | 关键经营结论（Claim）的有效证据覆盖率 `≥ 95%`                               | 结论必须附带 SQL、代码、口径与数据新鲜度证据，不靠模型猜因果           |
| **安全**     | 跨租户数据泄漏 = `0`，未审批高风险外部写入 = `0`                            | 谁能看哪区哪表、谁能批哪笔动作，全部由系统代码硬卡死                   |
| **可靠**     | 关键 Run 全程有 Timeline（时间线），故障注入恢复成功率 `≥ 99%` `[课程目标]` | 长任务断了能续、错在何处可查，不是黑盒跑崩重来                         |
| **演进**     | 按 M0 → M5 里程碑推进，每阶段都有可见增量与验收证据                         | 先跑通工程骨架，再逐课叠加模型底座、执行内核、上下文、工具、记忆和评测 |
| **可控迭代** | 每次版本变更产出完整版本元组、Eval 报告与回归门禁结果                       | 改了 Prompt、模型或工具到底变好还是变差，用数据说话不凭感觉            |

> **先划清 M0 起步边界**：M0 阶段只做**只读分析 + 不可变调整草稿**（例如生成广告预算调整草稿交外部平台发布），绝不让 Agent 直接改动真实资金、价格或库存；本课落盘的初始脚手架先验证工程链路、契约与数据隔离，真实模型调用与推理循环从第 11 课开始逐课接入。

### 1.2 核心术语大白话速查表

> 下面这些架构与工程词会贯穿整个 Compass 项目，先花 1 分钟看懂它们的白话意思，后面读设计文档和敲命令就完全不费劲。

| 术语 / 缩写                        | 大白话解释                                                                                   | 在第 10 课与 Compass 里的作用                                                                                    |
| ---------------------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| **Monorepo（多语言单仓）**         | 把前端、后端、接口契约、部署配置和工具脚本放进**同一个 Git 仓库**统一管理                    | 同一需求的前后端和契约一次提交同步变更，也让 AI Coding 工具能读到完整跨服务上下文                                |
| **BFF（Backend for Frontend）**    | 贴着前端网页跑的“专属后端大门”，在 Compass 里就是 `apps/web` 的 Next.js 服务端               | 替浏览器管登录会话、权限校验、页面数据聚合与 SSE 转发，让浏览器绝不直接碰数据库密码或模型密钥                    |
| **SDD（Spec-Driven Development）** | 规格驱动开发：先写清楚需求文档（PRD）和技术方案并评审，再动笔写代码和验收                    | 防止 AI Coding 凭模糊指令乱写一通，所有需求按 `mai-specs/NNN-<slug>/` 留痕推进                                   |
| **RLS（Row-Level Security）**      | 数据库的“行级安全门禁”，由 PostgreSQL 按当前登录角色自动过滤每一行数据                       | 企业多租户和区域隔离的纵深防线（如华东账号查表时数据库底层自动只露华东行），但注意表拥有者会绕过它               |
| **契约先行（Contract-First）**     | 先定死唯一一份接口数据格式真源，自动生成双方代码和校验规则，禁止各写各的                     | 以 Python Agent 的 Pydantic DTO 和路由为唯一源，用 `pnpm contracts` 自动生成 OpenAPI / JSON Schema / Web TS 类型 |
| **Autonomous First Hybrid**        | “自主优先的混合架构”：开放分析交给 Agent 自主探索规划，红线和稳定步骤锁进确定性流程          | 兼顾开放经营诊断的灵活性和企业级权限、预算、审批的确定性                                                         |
| **演进式模块化单体**               | 起步不急着拆十几个微服务，而是先把内部模块、数据归属和接口边界划清，等真有压力再拆           | 避免过早陷入分布式运维泥潭，同时保留未来随时拆服务的干净切口                                                     |
| **ADR（架构决策记录）**            | 把“为什么选 A 不选 B、代价是什么、以后怎么变”写成简短档案（如 `docs/adr/0001-workspace.md`） | 三个月后回头看，依然知道当初为什么这样设计，不会反复推翻重来                                                     |
| **Provision / Migrate / Seed**     | 建库授权（建独立库和受限账号）→ 结构迁移（按版本建表改表）→ 样本初始化（灌入幂等演示数据）   | 把数据库初始化拆成三个职责分明的步骤，避免运行账号拥有删表改表的高危权限                                         |
| **Smoke（冒烟测试）**              | 像电工通电先看“冒不冒烟”一样，跑一遍最小端到端请求确认全链路接通                             | `pnpm smoke` 一键验证 `Web → BFF → Agent API → PostgreSQL` 是否真正打通                                          |

### 1.3 整课全景图（Compass 系统全景与数据边界）

```mermaid
flowchart TB
  Browser["用户浏览器 / DBeaver 数据库客户端"] --> Home["apps/home 独立官网（Next.js · 端口 8101 · 无后端依赖）"]
  Browser --> Web["apps/web 产品工作台与 BFF（Next.js · 端口 8100）"]

  Web -->|"服务端工程 CRUD：登录、租户、成员、权限"| WebDB[("compass_web（Web 自有主库 · 端口 55432）")]
  Web -->|"HTTP 契约 + Service Token / 委托身份 + SSE 透传"| Agent["apps/agent 推理与运行后端（FastAPI · 端口 8102）"]

  Agent -->|"核验当前成员与实时权限"| Web
  Agent -->|"Run、模型配置、3 天工程演示样本"| AgentDB[("compass_agent（Agent 自有主库 · 端口 55432）")]
  Agent -.->|"L11+ 统一 LLM Runtime 调用"| LLM["外部模型供应商（DeepSeek / OpenAI / 阿里云等）"]
  Agent -.->|"L15+ 只读查询网关（独立受限只读身份）"| RetailDB[("compass_retail（零售分析业务库 · 物理隔离）")]
  Agent -.->|"按需通过 HTTP 工具契约调用"| Memory["apps/memory 独立记忆服务（FastAPI · 端口 8103）"]
  Memory -.->|"L32+ 启用独立迁移与存储"| MemDB[("memory 自有库（独立 Schema 与账号）")]
  Browser -.->|"DBeaver 直连探查 111,055 单零售表"| RetailDB
```

顺着图四句话读懂整套系统的“地盘划分”：

1. **官网与产品分家**：`apps/home`（8101）纯做课程资料与原型展示，装好 Node 和 pnpm 就能独立启动；真正的业务入口是 `apps/web`（8100）。
2. **工程归 Web，推理归 Agent**：登录、租户、角色权限、审计这些常规工程管理由 `apps/web` 的 BFF 直接读写 `compass_web`，绝不绕道 Python；AI 推理、模型执行、工具编排和 Run 状态由 `apps/agent`（8102）全权负责，读写自己的 `compass_agent`。
3. **跨应用只认契约，绝不串库**：Web 调 Agent、Agent 找 Web 验权限、Agent 调 Memory（8103），全部走版本化 HTTP 契约，**任何服务都不允许直接查别的服务的数据库表**。
4. **平台库与零售业务库彻底隔离**：本地只起一个 PostgreSQL 17 容器（`127.0.0.1:55432`），但内部按库隔离——`compass_web`、`compass_agent`、`compass_retail` 互不掺和，模型生成的 SQL 永远不进平台系统库。

---

## 2. 拆解核心模块（这节课搭好的三大工程基石）

### 2.1 模块一：为什么选“自主 + Workflow 混合架构”与演进式模块化单体

1. **没它会怎样**：
   - 如果全押**纯固定 Workflow**（把流程图写死）：遇到“华东区 GMV 为什么下降？”这种开放经营诊断，原因可能是断码、可能是投放缩量、可能是竞品降价、也可能是某渠道数据还没到齐——流程图根本画不完，稍微换个问法就卡壳。
   - 如果全押**纯自由 Autonomous Agent**（放任模型循环自由发挥）：模型可能绕开口径定义自己编 SQL、无限重试烧光预算，甚至在没审批的情况下直接调用外部写入接口把广告预算改爆。
   - 如果立项第一天就照着“大厂终极图”直接拆十几个微服务、搭 Kubernetes 和消息队列：业务还没跑通第一条分析，团队 80% 精力全耗在容器联调和跨服务排查上。

2. **核心思路（大白话）**：
   - **决策权分层 = “老练分析师 + 严格风控流程”**：Compass 选择 **Autonomous First 的 Hybrid（自主优先混合架构）**。
     - **开放探索归自主主控**：主 Agent 根据任务动态组合三种范式——复杂多步问题先 **Plan and Execute**（先定计划、按新证据重规划），局部工具试探用 **ReAct**（观察一步决定下一步），独立取证子任务按需 **Multi-agent** 委派。
     - **稳定路径下沉为工具，高危红线锁进代码**：像“标准毛利拆解”“周报固定生成”这类高频稳定路径，下沉成确定性 Workflow 封装成 Tool / Skill 给 Agent 调用；而**身份权限校验、查询白名单、Token/费用预算、证据核验、人工确认与外部提交**，全部由确定性代码强制执行，模型无权绕过。
   - **系统演进 = “先修好隔断的模块化单体，按真实压力再拆楼”**：起步只保留精简的可部署应用（`home`、`web`、`agent`，加脚手架级 `memory` 和按需 `worker`），Dispatcher 投递和 Sandbox 控制先作为 `agent` 内部模块维护，沿着 M0 → M5 随着真实瓶颈逐课演进。

3. **拿一个真实例子走一遍（“华东区 GMV 为什么下降？”）**：
   - **输入**：华东区域总经理在工作台提问：“这周华东区 GMV 为什么掉了？”
   - **确定性护栏先卡位**：Web BFF 校验登录身份和“仅华东区域”数据边界；语义层锁定本租户批准的“支付 GMV”口径，并先检查各渠道数据新鲜度（排除报表晚到假跌）。
   - **自主主控动态探索**：Agent 制定分步计划 → 先查华东各渠道拆解（发现线下标准店正常、抖音与小程序下跌）→ 进一步下钻商品 SKU 与库存（发现主推跑鞋 R100 虽总库存高，但华东仓 41/42 热门尺码因补货延期断货）→ 在隔离沙箱算贡献度与对比图表。
   - **确定性收口交付**：校验每条核心判断都挂上 SQL 和库存证据（标明证据范围与归因限制，不乱写“已证实因果”）；若建议触发跨仓调拨或预算调整，只生成**不可变调整草稿**推给业务负责人确认，绝不私自改动外部系统。

4. **关键边界与演进触发条件（来源：`TECH_DESIGN.md` 第 4.2 节与第 9 节）**：

| 控制点 / 演进项                           | 谁说了算（所有者）            | 铁律边界 / 何时才允许拆分演进                                                       |
| ----------------------------------------- | ----------------------------- | ----------------------------------------------------------------------------------- |
| 下一步分析与重规划                        | Agent Harness 策略            | 受预算、权限、Verifier 与停止条件约束，不能无限循环                                 |
| 数据查询与工具授权                        | 代码侧 Policy / Query Gateway | 模型提议不等于授权；执行前必须实时重查当前用户权限                                  |
| 高风险外部动作                            | 有权限的业务负责人            | 决定绑定具体对象版本、范围、预算与有效期；草稿一改旧授权立即作废                    |
| 拆分独立 `worker` + 持久引擎              | 按需演进（M2 起）             | 只有出现定时、离线、跨重启恢复或长时间人工等待需求时才启用                          |
| 拆分独立 LLM Runtime / Query Gateway 服务 | 按证据演进                    | 只有多应用共享路由/凭据硬隔离/压测确认争抢 API 资源时才拆，不为“听起来像企业级”而拆 |
| 引入 Kubernetes                           | 后期运维演进                  | 只有多机容量、滚动升级和团队运维能力到位时切换；教学与早期阶段用 Docker Compose     |

---

### 2.2 模块二：四应用职责与数据所有权边界（`home` / `web` / `agent` / `memory` + 独立库）

1. **没它会怎样**：
   - 如果 Web 页面和 Agent 后端共享同一个数据库、随便互相 `JOIN` 甚至互相 `import` 代码：改一张用户会话表可能把 Agent 跑崩；Agent 里的模型一旦被提示词注入，手里拿着同一个高权限数据库连接就能顺手翻看全平台租户账号表；哪怕想把某个服务独立扩缩容，也会因为盘根错节的表依赖完全拆不开。

2. **核心思路（大白话）**：
   - **双语言各干最擅长的活**：前端和交互密集型 BFF 用 **TypeScript（Next.js + React）**，类型安全且 UI 生态成熟；大模型、数据分析、Python 沙箱与评测生态集中在 **Python（FastAPI + Pydantic）**。
   - **四应用“各扫门前雪，各管各的账本”**（注：M0 脚手架另备有按需启用的无端口 `apps/worker` 进程骨架，用于后续后台持久任务；核心常驻 HTTP 应用为以下 4 个）：
     - **`apps/home`（8101）**：纯展示官网与课程指南，零后端、零数据库依赖。
     - **`apps/web`（8100）**：产品工作台 + BFF，直接承包账户、租户、成员、角色、权限、登录会话、通知审计与通用配置这些**工程 CRUD**，拥有独立主库 `compass_web`（迁移单位 `web/main`）。
     - **`apps/agent`（8102）**：专注 Agent Runtime、大模型路由、工具执行、Run / Step / Event 状态机、运行证据与报告看板对象，拥有独立主库 `compass_agent`（迁移单位 `agent/main`）。
     - **`apps/memory`（8103）**：独立承载跨会话记忆（以及后续通用文件解析与知识生命周期），拥有独立库 `memory/main`；M0 阶段先交付健康检查脚手架，等记忆能力课次再接入持久化。
   - **数据库管理三层隔离**：按 `<app>/<database-key>` 管理，每个库配齐三类角色——**建库管理员（provision）**、**迁移账号（migrator）**、**低权限运行账号（runtime，绝对不给建表/删表 DDL 权限）**。

3. **拿一个真实例子走一遍（用户登录 → 发起分析 → 查数返回）**：
   - **第 1 步（工程 CRUD 不绕 Agent）**：分析师在浏览器访问 `http://127.0.0.1:8100/login` 登录并切换“华东区域”工作区 → 请求落在 `apps/web` BFF，直接读写 `compass_web` 校验密码、签发 `HttpOnly` 会话 Cookie、记录审计日志，全程不需要打扰 Python `agent`。
   - **第 2 步（推理请求过契约不直连）**：分析师发起分析或打开 `/demo` → `apps/web` BFF 在服务端读取 `AGENT_API_URL`（仅服务端可见，`server-only` 隔离），携带委托身份/服务令牌通过 HTTP 契约调用 `apps/agent`（8102）。
   - **第 3 步（权限复核 + 隔离查数）**：`apps/agent` 绝不轻信浏览器传来的“我是管理员”字段，而是向 `apps/web` 核验当前实时权限，在自己的 `compass_agent` 落盘 Run 与事件，再通过独立受限只读通道去查业务数据源，最后经 SSE 流式返回给 BFF 透传到浏览器（响应头强制 `no-store`，绝不进公共缓存）。

4. **四应用职责与数据所有权速查表（来源：`docs/database-migrations.md` 与 `apps/README.md`）**：

| 应用短名 | 默认端口 | 技术栈                   | 权威数据归属（逻辑库）                                                         | 严禁越过的红线                                                           |
| -------- | -------- | ------------------------ | ------------------------------------------------------------------------------ | ------------------------------------------------------------------------ |
| `home`   | `8101`   | Next.js / React / TS     | 当前无业务库                                                                   | 不依赖 Python、数据库或模型密钥；不混入产品业务鉴权                      |
| `web`    | `8100`   | Next.js App Router / BFF | `compass_web`（`web/main`）：账户、会话、租户、角色权限、审计与通用配置        | 浏览器不持数据库凭据；不直连 `compass_agent` 或零售库；不存模型明文密钥  |
| `agent`  | `8102`   | Python 3.13 / FastAPI    | `compass_agent`（`agent/main`）：演示样本、模型配置、Run/Step/Event 与运行状态 | 禁止直接查 `compass_web` 业务表；模型生成的 SQL 严禁打进 `compass_agent` |
| `memory` | `8103`   | Python 3.13 / FastAPI    | `memory/main`（M0 先做健康检查脚手架，后续接独立记忆与文件存储）               | 不读 Agent 数据库配置；跨服务只暴露 HTTP 契约，禁止跨库外键              |

---

### 2.3 模块三：本地工具链与首次初始化流程（`pnpm setup`、`db:provision`、零售业务库准备）

1. **没它会怎样**：
   - 双语言项目最容易在第一天劝退所有人：Node 版本差一个小版本导致锁文件报错、Python 虚拟环境装错解释器、Windows 把代码放在 `/mnt/c/` 导致热重载卡死、直接敲 `pnpm -F web dev` 绕过了根 `.env` 加载结果一路报“缺少数据库连接”、或者把 973 MiB 的零售大 SQL 直接灌进 `compass_agent` 把应用库搞得一团糟。

2. **核心思路（大白话）**：
   - **三把锁管住双语言工具链**：
     - 仓库根目录用 `.node-version`（`24.12.0`）、`package.json`（`pnpm@11.3.0`）、`.python-version`（`3.13.16`）和 `uv 0.13.0` 把版本钉死；两份锁文件 `pnpm-lock.yaml` 与 `uv.lock` 保证所有人装出来的依赖一模一样。
     - **Turborepo 当总调度员**：给 Python 应用也放一个极简的 `private: true` 的 `package.json` 当“任务插座”，这样根命令一句 `pnpm dev` / `pnpm check` / `pnpm build` 就能同时调度前端和 Python 任务；但 Python 真正的运行依赖永远归 `pyproject.toml` 和 `uv.lock` 管。
     - **一条黄金口诀记牢**：筛选子应用一定要写 **`pnpm <任务> -F <应用短名>`**（比如 `pnpm dev -F web`），把 `-F` 放在任务名**后面**！因为 `scripts/tasks.mjs` 负责自动加载根 `.env` 和翻译短名；如果写成 `pnpm -F web dev`，会直接绕过根入口，报缺环境变量。
   - **本地一容器三独立库 + 双校验大文件**：Docker Compose 只拉起 1 个 PostgreSQL 17 容器（绑定本机 `127.0.0.1:55432`），通过 `db:provision` 自动建出 `compass_web` 与 `compass_agent` 及其三层角色；111,055 单的零售数据则走 Git LFS 分发、`pnpm data:prepare` 双重 SHA-256 校验解压，最后单独导入 `compass_retail`。

3. **拿一个真实例子走一遍（零基础首次初始化完整流水线）**：
   - **前提环境**：macOS / Linux 直接在终端操作；Windows 推荐在 **WSL2（Ubuntu 原生目录如 `~/workspace/compass`）** 操作并开启 Docker Desktop 的 WSL Integration（切勿放 `/mnt/c/` 下），装好 Git、Git LFS、Node `24.12.0`、pnpm `11.3.0`、uv `0.13.0`、Docker Compose v2、DBeaver 和 `my-ai-infra`（`mai` CLI）。
   - **第一步：装依赖、生契约、做体检**（全在 Compass 根目录执行）：
     ```bash
     cp -n .env.example .env           # 只放根目录，禁止复制到 apps/web/ 或提交 Git
     pnpm install --frozen-lockfile    # 按锁文件装 Node 与工程脚本依赖
     pnpm setup                        # uv sync 锁装全部 Python 包 + 生成前后端契约
     pnpm doctor                       # 检查 node / pnpm / uv / docker compose / docker info / .env
     ```
   - **第二步：启库、建独立库与角色、跑迁移、灌 3 天演示样本**：
     ```bash
     pnpm db:up                        # 启动本地 PostgreSQL 17（127.0.0.1:55432）并等健康检查
     pnpm db:provision -F web          # 创建 compass_web 及 owner/migrator/runtime 角色
     pnpm db:provision -F agent        # 创建 compass_agent 及 owner/migrator/runtime 角色
     pnpm db:migrate                   # 按序执行 Web 与 Agent 独立迁移
     pnpm db:seed                      # 幂等写入 Agent 3 天 397 单合成演示样本（重复跑安全）
     ```
     （如需初始化教学租户与 6 个演示账号，在 `.env` 配好 12～128 位 `WEB_FIXTURE_PASSWORD` 后运行 `pnpm db:seed -F web -- --fixture teaching`，或用 `pnpm db:manage -F web -- create-user ...` 手动建平台管理员。）
   - **第三步：拉取、校验并导入 111,055 单零售业务库（独立于应用库）**：
     ```bash
     git lfs install
     git lfs pull --include="$(git rev-parse --show-prefix)data/retail/compass-retail.sql.gz" --exclude=""
     pnpm data:prepare                 # 纯 Node 标准库校验 .gz 和解压后 .sql 两份 SHA-256
     ```
     解压得到约 `973 MiB` 的 `data/retail/compass-retail.sql`（本地忽略提交），再单独建 `compass_retail` 库导入并核验订单数：
     ```bash
     docker compose -f deploy/compose/compose.yaml exec -T postgres \
       psql -U compass -d compass -c "CREATE DATABASE compass_retail;"
     docker compose -f deploy/compose/compose.yaml exec -T postgres \
       psql -X -U compass -d compass_retail -v ON_ERROR_STOP=1 < data/retail/compass-retail.sql
     docker compose -f deploy/compose/compose.yaml exec -T postgres \
       psql -U compass -d compass_retail -c \
       "SELECT tenant_id, count(*) AS orders FROM retail_course.order_header GROUP BY tenant_id ORDER BY tenant_id;"
     ```
     你会看到主案例租户 `101` 加隔离租户 `102`/`103` 合计 **111,055 单**（覆盖 71 张业务表 + 1 张公开材料表 `retail_course.course_asset`，含 160 SPU、1,280 SKU）。

4. **关键参数与常见翻车兜底表**：

| 环节                | 锁定值 / 关键规则                                                                | 常见报错与兜底办法                                                                                                              |
| ------------------- | -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| 核心工具链          | Node `24.12.0` / pnpm `11.3.0` / uv `0.13.0` / Python `3.13.16`                  | 先跑 `pnpm doctor` 看哪项 `FAIL`；切记只开发 `home` 官网时无需装 Python                                                         |
| 根 `.env` 规则      | 仅存仓库根目录；`COMPASS_DEMO_ENABLED=true` 才开 `/demo`                         | 若报缺 `WEB_DATABASE_URL`，90% 是把 `pnpm dev -F web` 写成了 `pnpm -F web dev`                                                  |
| `pnpm data:prepare` | 校验 `compass-retail.sql.gz`（~117 MiB）与 `.sql`（~973 MiB）两份 SHA-256        | 报错读到 LFS 指针 → 说明没跑 `git lfs pull`；脚本失败绝不覆盖已有合法 `.sql`                                                    |
| DBeaver 导入大 SQL  | 约 1 GiB 文件不可直接拖进纯文本编辑器执行                                        | 用 SQL Editor 的 **Execute SQL Script natively** 或直接走上面的 `docker compose exec ... psql`                                  |
| 两套零售库形态边界  | `compass_retail`（`retail_course` schema，无 RLS）供 DBeaver 探查和普通 SQL 练习 | 到第 15 课接入 Agent 受限只读查询时，再用 `pnpm data:seed publish` 另发一套带 `core` schema + RLS + `*_a_east` 受限角色的独立库 |

---

## 3. 项目脚手架与目录导览（不用啃全仓，看懂这张地图）

### 3.1 仓库核心目录与关键启动命令地图

Compass 根目录看起来文件不少，但按职责拆开其实非常规整，核心就这几块（详细历史决策见 [ADR 0001](../../../docs/adr/0001-workspace.md)、[根 README](../../../README.md) 及参考仓 `compass-ref/docs/guides/pre-lesson-14-setup.md`）：

| 目录 / 文档                                                                       | 归属角色                   | 一句话说清它干嘛                                                                                                                                                                                                                        |
| --------------------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [apps/home](../../../apps/home/README.md)                                         | 独立官网（`8101`）         | 课程介绍、架构图解、交互原型与脚手架说明，纯 Node 即可启动                                                                                                                                                                              |
| [apps/web](../../../apps/web/README.md)                                           | 产品工作台 + BFF（`8100`） | Next.js 页面、身份/租户/权限 CRUD、`db/main/` 独立迁移、`src/generated/` 契约副本                                                                                                                                                       |
| [apps/agent](../../../apps/agent/README.md)                                       | Agent 主后端（`8102`）     | FastAPI 推理后端、`schemas.py` 契约真源、`migrations/` 迁移源与 3 天样本 `seed.py`                                                                                                                                                      |
| [apps/memory](../../../apps/memory/README.md)                                     | 记忆服务（`8103`）         | 独立记忆 FastAPI 服务（M0 先做健康检查脚手架，后续接独立存储与召回）                                                                                                                                                                    |
| [packages/](../../../packages/README.md)                                          | 共享包准入区               | M0 刻意留空；只有**至少 2 个独立 app 真实消费**时才提取代码（UI 和 BFF 同属 `web` 不算两个）                                                                                                                                            |
| [contracts/](../../../contracts/README.md)                                        | 自动生成的网络契约         | 由 `pnpm contracts` 从 Python 导出 OpenAPI 与 JSON Schema，**严禁手工修改**                                                                                                                                                             |
| [data/retail/](../../../data/retail/README.md)                                    | 合成零售数据包             | Git LFS 压缩包、双份 SHA-256 摘要和 111,055 单学员导入说明                                                                                                                                                                              |
| [tools/data-seed/](../../../tools/data-seed/README.md)                            | 离线数据生成与发布工具     | `pnpm data:seed` 对应的 Python 工具，负责零售候选库生成、校验、受限角色发布与回切                                                                                                                                                       |
| [scripts/](../../../scripts/README.md)                                            | 根任务编排与质量门禁       | [tasks.mjs](../../../scripts/tasks.mjs)、[doctor.mjs](../../../scripts/doctor.mjs)、[smoke.mjs](../../../scripts/smoke.mjs)、[contracts.mjs](../../../scripts/contracts.mjs)、[check-workspace.py](../../../scripts/check-workspace.py) |
| [deploy/](../../../deploy/README.md)                                              | 容器与本地依赖编排         | PostgreSQL 17 等本地 Docker Compose 配置及各应用独立容器镜像                                                                                                                                                                            |
| [docs/](../../../docs/README.md) & [agent-rules.md](../../../docs/agent-rules.md) | 工程宪法与决策档案         | `AGENTS.md` 软链指向 `docs/agent-rules.md`，收纳 ADR、数据库规范与编码约定                                                                                                                                                              |
| `mai-specs/` & `.my-ai-infra.json`                                                | SDD 规格工作区与 AI 资产   | 按 `NNN-<slug>/` 管 PRD/设计/验收，靠 `mai init` 装配课程配套 SDD Skill                                                                                                                                                                 |

**日常高频启动与检查命令速查**：

| 你想做什么         | 在 Compass 根目录敲什么                   | 说明                                                                 |
| ------------------ | ----------------------------------------- | -------------------------------------------------------------------- |
| 只看课程官网       | `pnpm dev -F home`                        | 只需 Node + pnpm，打开 `http://127.0.0.1:8101`                       |
| 启动核心开发链路   | `pnpm dev -F home -F web -F agent`        | 同时拉起官网、工作台与 Agent（`pnpm dev` 会启动全部应用）            |
| 校验端到端连通     | `pnpm smoke` 或 `pnpm smoke --memory`     | 另开终端执行，验证 `Web → BFF → Agent → PostgreSQL` 及 Memory 就绪   |
| 改完接口同步契约   | `pnpm contracts` / `pnpm contracts:check` | 前者重新导出契约与 TS 类型；后者在临时目录检测是否有漂移             |
| 跑全仓静态质量门禁 | `pnpm check`                              | 串起工具测试、格式、脚本 lint、契约漂移、跨 app 边界检查及各应用单测 |

### 3.2 最值得看懂的两段关键架构约束（源码实证）

口头喊“架构规范”很容易沦为废纸，Compass 脚手架最值得学习的一点，是把关键架构约束**直接写进自动化脚本做成硬门禁**。看懂下面这两段不到 25 行的代码，就真正看懂了这个 Monorepo 的护城河：

**片段 1：双语言依赖对齐 + 禁止跨 App 导入的硬门禁（[scripts/check-workspace.py](../../../scripts/check-workspace.py) 第 22～43 行）**

```python
for name, p in projects.items():
    config = tomllib.loads((p / "pyproject.toml").read_text())
    sources = config.get("tool", {}).get("uv", {}).get("sources", {})
    expected = {node_names[n] for n, v in sources.items() if v.get("workspace")}
    node = json.loads((p / "package.json").read_text())
    actual = {n for n, v in node.get("dependencies", {}).items() if v.startswith("workspace:")}
    assert actual == expected, f"Dependency graph mismatch: {name}: {actual} != {expected}"
    for file in (p / "src").rglob("*.py"):
        for item in ast.walk(ast.parse(file.read_text())):
            imports = (
                [a.name for a in item.names]
                if isinstance(item, ast.Import)
                else [item.module or ""]
                if isinstance(item, ast.ImportFrom)
                else []
            )
            for module in imports:
                for app, modules in app_modules.items():
                    assert p.name == app or module.split(".")[0] not in modules, (
                        f"Cross-app import: {file}: {module}"
                    )
print("Workspace dependency graphs and Python app boundaries match.")
```

这段门禁干了两件极狠的事：

- **防 Turbo 缓存漏算**：对比 `pyproject.toml` 里的 uv 内部依赖和 `package.json` 里的 `workspace:*` 依赖是否完全一致——少写一边，Turborepo 就会以为下游没受影响而命中过期缓存。
- **防跨应用偷导源码**：直接用 Python `ast` 扫遍每个 Python app 的源码，只要发现 `apps/memory` 里偷着 `import compass_agent`（或反之），`pnpm check` 立刻红灯阻断，把“跨应用只能走契约”落到代码级。

**片段 2：运行任务与缓存任务隔离、Node 与 Python 指纹分离（[scripts/tasks.mjs](../../../scripts/tasks.mjs) 第 16～31、51～62 行）**

```js
const runtimeTasks = new Set([
  "dev",
  "db:migrate",
  "seed",
  "db:provision",
  "db:apply-sql",
  "db:manage",
  "test:integration",
  "test:setup",
  "test:e2e",
]);
const runtime = args.some((arg) => runtimeTasks.has(arg));
// 只有运行类任务才加载本地 .env，构建与静态检查任务全程保持无密钥状态
if (runtime && existsSync(path.join(root, ".env"))) {
  process.loadEnvFile(path.join(root, ".env"));
}
// 缓存类任务把 Node 与 Python 工具链指纹分开计算，缺少 Python 绝不阻塞独立 Node 应用
if (!runtime) {
  const venvPython = path.join(
    root,
    process.platform === "win32" ? ".venv/Scripts/python" : ".venv/bin/python",
  );
  env.CI_TOOLCHAIN_ID = [process.platform, process.arch, process.version, version("pnpm")].join(
    "|",
  );
  env.PYTHON_TOOLCHAIN_ID = [version("uv", true), version(venvPython, true)].join("|");
}
```

大白话拆解这背后的三层巧思：

- **安全不漏密钥**：`build`、`lint`、`typecheck`、`test` 等可缓存任务压根不加载 `.env`，从根上杜绝本地数据库密码或 API Key 混进构建缓存和构建产物。
- **缓存不骗人**：把平台架构、Node、pnpm、uv、Python 真实版本拼成指纹传给 Turborepo，一旦升级了工具版本，旧缓存自动失效。
- **互不拖后腿**：`version("uv", true)` 传了 `optional = true`，并且配合 [turbo.json](../../../turbo.json) 把 `PYTHON_TOOLCHAIN_ID` 仅绑到契约和 Python 任务上——只改 `home` 官网的前端同学哪怕本机没装 Python，照样丝滑启动和构建。

---

## 4. 常见立项误区 vs Compass 工程取舍（4 个关键架构抉择）

立项最值钱的不是堆砌高级名词，而是清楚“**我们放弃了什么诱人但有害的做法，换来了什么长期收益**”。下面 4 个取舍贯穿整个 Compass：

### 取舍 1：为什么不一开始就上微服务？（演进式模块化单体 vs 过早拆服务）

- **常见立项误区**：一听“企业级多租户 Agent”，立马在架构图里画出 10 多个独立微服务（Auth、Tenant、Agent-API、Dispatcher、Planner、Sandbox-Gateway、SQL-Service、Memory、Report、Notify……），再配 Kafka、Service Mesh 和 K8s，觉得这样才显得专业。
- **Compass 的取舍**：起步严格收敛应用数量，默认核心链路只需要 `home`、`web`、`agent` 三个常驻应用，`memory` 按记忆能力边界独立，`worker` 按后台持久任务需求启用；Dispatcher 投递和 Sandbox 控制保留在 `agent` 内部模块里，共享包 `packages/` 坚持“没有两个真实独立 app 消费就不创建”。
- **为什么这样更好**：在需求与核心抽象（Run/Step、Context、Tool）还在高频迭代时，过早拆微服务会把一次简单改动变成跨 4 个仓库的联调与版本地狱，还会把 AI Coding 赖以生效的上下文切得支离破碎。先把**模块化边界和契约**修好，等实测出现独立伸缩或凭据硬隔离压力时，再顺着清晰边界把模块拎出去，才是真“演进式架构”。

### 取舍 2：为什么不共享数据库，而是按应用独立分库与分角色？

- **常见立项误区**：反正都在同一台 PostgreSQL 上，把用户表、租户表、Run 记录表、模型密钥表、记忆表全塞进一个 `compass` 库里，Agent 缺用户信息直接 `JOIN users`，Web 看运行日志直接连 Agent 的表，写起来又快又省事。
- **Compass 的取舍**：严格执行 [数据所有权与迁移规范](../../../docs/database-migrations.md)——每张权威表只有一个 owner，按 `<app>/<database-key>` 拆分 `compass_web`、`compass_agent`、`memory/main`；即便本地共用 1 个 PostgreSQL 容器，也隔离成独立 database、独立迁移历史、独立 `provision / migrator / runtime` 三层角色（运行账号绝不持 DDL 权限），跨 app 只能走 API 契约与逻辑 ID。
- **为什么这样更好**：共享数据库是架构里最隐蔽的“水泥耦合”——今天省了一个 HTTP 接口，明天 Web 改个字段名直接把 Agent 线上搞崩；更危险的是权限爆炸半径失控，一旦 Agent 的某个工具或 SQL 链路失守，同库里的全平台账号、会话和审计表全裸奔在攻击面里。

### 取舍 3：为什么坚持“契约单一真源”，禁止前后端各自手写类型？

- **常见立项误区**：Python 后端写完接口发一段 JSON 示例到群里，TypeScript 前端照着肉眼抄一份 `interface`，后端改了个字段名或把 `int` 改成 `string` 忘了通知，联调才发现页面白屏。
- **Compass 的取舍**：以 `apps/agent/src/compass_agent/schemas.py` 与 FastAPI 路由作为唯一真源，通过 `pnpm contracts` 一键串联 `export-contracts.py` 和 `openapi-typescript`，自动产出 `contracts/*.json`（OpenAPI 与 JSON Schema）和 `apps/web/src/generated/`（TS 类型与运行时校验 Schema），并由 `pnpm contracts:check` 在 CI 和 `pnpm check` 里卡死防漂移；同时，BFF 层在拿到 Agent 响应后还会用生成的 JSON Schema 做**运行时校验**，不兼容统一返回 `503` 且 `no-store`，不把内部脏报错直接捅给浏览器。
- **为什么这样更好**：TypeScript 编译期类型管不到网络运行时发来的真实 JSON。单一真源 + 编译期类型 + BFF 运行时校验，把跨语言（Python ↔ TypeScript）最容易烂尾的接口对齐问题，变成了一条 3 秒跑完的自动化命令。

### 取舍 4：为什么本地要把“3 天工程演示库”和“111,055 单零售业务库”彻底隔离？

- **常见立项误区**：把 973 MiB 的零售交易数据直接导进 `compass_agent`，或者干脆省掉轻量的演示样本，让单元测试和冒烟测试全去查百万行大表。
- **Compass 的取舍**：本地数据清楚分成三层用途、绝不混装：
  1. **3 天固定工程样本**（`compass_agent` 里由 `pnpm db:seed` 幂等写入的 397 单、营业额 `4,000,000` 分）：毫秒级初始化，专供 M0 链路和 `pnpm smoke` 做确定性验收；
  2. **111,055 单扁平零售诊断库**（`compass_retail` 下的 `retail_course` schema，由 `pnpm data:prepare` 双 SHA-256 校验后导入）：专供 DBeaver 探查表结构和普通 SQL 练习，平时重置 `compass_web` / `compass_agent` 时完全不用重新导入近 1 GiB 大文件；
  3. **第 15 课起的受限只读发布库**（由 `pnpm data:seed publish` 发布的 `core` schema + RLS + `*_a_east` 受限只读角色）：专供 Agent 跑真实分析查询，确保模型 SQL 永远碰不到平台应用库。
- **为什么这样更好**：既保住了日常开发的敏捷（改坏应用库 5 秒重建，零售大库毫发无损），又提前立下了企业级生产红线——**分析数据源和 Agent 平台系统库天生必须是两套连接、两套账号、两套权限边界**。

---

## 5. 动手验证：2 个 5 分钟小实验（亲眼看脚手架护栏生效）

> 光看架构图容易觉得“规则挺多”，亲手跑一遍体检、再故意触发一次红灯门禁，整个脚手架的设计意图瞬间就刻进脑子里了。

### 实验 1：环境体检与全链路冒烟验证（`pnpm doctor` + `pnpm smoke`，约 2 分钟）

1. **第一步：跑工具链体检**（在 Compass 根目录执行）：
   ```bash
   pnpm doctor
   ```
   **你会看到**：终端依次核验 5 项本地工具和 `.env`，正常环境全部输出 `OK`：
   ```text
   OK node --version: v24.12.0
   OK pnpm --version: 11.3.0
   OK uv --version: uv 0.13.0 ...
   OK docker compose version: Docker Compose version v2...
   OK docker info --format {{.ServerVersion}}: ...
   OK .env
   ```
2. **第二步：跑通 M0 端到端冒烟测试**（确认 `pnpm db:up`、迁移和 `pnpm db:seed` 已完成，并且一个终端已启动 `pnpm dev -F home -F web -F agent` 或完整应用）：
   ```bash
   # 在另一个终端执行（如同时启动了 Memory 可追加 --memory）
   pnpm smoke
   ```
   **你会看到**：[scripts/smoke.mjs](../../../scripts/smoke.mjs) 依次探测 Agent `/healthz`、`/readyz`、Web `/healthz`、Web 首页以及 BFF `/api/demo/overview`，严格断言响应头 `cache-control: no-store` 与 3 天 397 单合成数据（`source === "synthetic-fixture"`、`revenue_minor === 4000000`、`orders === 397`、`days === 3`），通过后输出：
   ```text
   Smoke passed: Web → BFF → API → seeded PostgreSQL.
   ```
3. **顺手加测一个高频坑**：试试看把启动命令故意写反成 `pnpm -F web dev`，对比 `pnpm dev -F web` 的输出，亲身体会为什么必须把 `-F` 放在任务名后面（走根 `scripts/tasks.mjs` 才能加载根 `.env`）。

### 实验 2：契约漂移与跨 App 边界门禁破坏性小实验（约 3 分钟）

1. **先看绿色基线**（Compass 根目录，Windows PowerShell 建议先设 `$env:PYTHONUTF8 = "1"`）：
   ```bash
   pnpm contracts:check
   uv run --locked python scripts/check-workspace.py
   ```
   正常会分别输出 `Contracts match their Python source.` 和 `Workspace dependency graphs and Python app boundaries match.`。
2. **故意制造“手改契约漂移”**：打开 `contracts/demo-overview.schema.json`，在文件末尾随意加一个空格或改动某个字段描述后保存，再跑一次：
   ```bash
   pnpm contracts:check
   ```
   **观察现象**：脚本会在临时目录重新从 Python 源码导出并逐字节比对，立刻抛错拦停：`Contract drift: contracts/demo-overview.schema.json; run pnpm contracts`——证明“禁止手改派生物”不是口号，而是 CI 级硬闸门。
3. **（可选）再试一次“跨 App 偷导源码”**：在 `apps/memory/src/compass_memory/` 下任一 `.py` 文件顶部临时加一行 `import compass_agent`，运行 `uv run --locked python scripts/check-workspace.py`，你会看到 AST 检查立刻抛出 `AssertionError: Cross-app import: ...`。
4. **实验完立刻还原**：
   ```bash
   git checkout -- contracts/demo-overview.schema.json
   # 若做了第 3 步，也一并还原对应文件：
   # git checkout -- apps/memory/src/compass_memory/
   ```

---

## 6. 合上笔记能讲清楚（3 分钟立项答辩串讲 + 高频追问）

### 6.1 3 分钟口语化立项答辩串讲

如果面试官或技术评审委员会让你在 3 分钟内讲清“你从零立项一个企业级多租户 DataAgent，第一次架构选型是怎么拍板的”，照着这四步讲最稳：

1. **先把真实业务与痛点立住**：我们面向的是像“行野运动集团”这样的全渠道多租户零售企业——多品牌、240 家门店、全渠道履约退货分离、SPU/SKU 断码与大促毛利异常交织。传统 BI 只能做固定报表答不了多步下钻，普通 Chat Demo 又会瞎猜指标口径、拿不出证据还不敢连真实业务库。所以我们的目标不是“自然语言转 SQL 玩具”，而是做到**复杂分析提效、关键结论有证据、跨租户与高风险零越权、长任务可恢复、版本可评测**。
2. **讲清两大核心架构拍板**：
   - 在 Agent 决策权上，我们选 **Autonomous First 的 Hybrid 架构**——开放分析的规划、取证、重规划交给自主主控（按任务组合 Plan-and-Execute、ReAct、Multi-agent），把稳定重复流程下沉成 Tool/Skill，同时把**口径、权限、预算、证据核验和人工确认**全锁在确定性代码里。
   - 在工程形态上，我们选 **TypeScript + Python 双语言 Monorepo + 演进式模块化单体**——Next.js 承载 `home` 官网和 `web` 产品工作台/BFF，Python FastAPI 承载 `agent` 推理后端和独立 `memory` 服务（长任务按需起 `worker`）；用 Turborepo + pnpm + uv 统一编排，但坚持**每个应用独立数据库、独立迁移、三层账号角色隔离**，跨应用只走版本化契约，绝不串库、绝不跨 app 导源码。
3. **亮出防烂尾的工程护栏**：为了让这套架构在多人协作和 AI Coding 下不走样，脚手架第一天就落地了四把硬锁——① Python Pydantic DTO 为**契约单一真源**，`pnpm contracts:check` 防漂移 + BFF 运行时校验；② `check-workspace.py` 用 AST 自动抓跨 app 导入和依赖图漏声明；③ 根 `tasks.mjs` 把运行任务和缓存任务彻底隔离，密钥不进构建缓存；④ 3 天轻量演示样本、111,055 单零售诊断库与后续受限只读发布库严格物理隔离。
4. **诚实说明 M0 验证边界与演进路线**：第 10 课 M0 阶段先用 3 天 397 单合成样本打通了 `Web → BFF → Agent API → PostgreSQL` 的全链路、契约无漂移、迁移幂等和双校验零售入库；当前尚未接入真实大模型、企业 OIDC 或高风险外部写入，接下来按 M1～M5（LLM Runtime → 执行内核与沙箱 → Context/语义/工具 → Memory → EvalOps）逐课加能力、逐课留 ADR 和验证证据。

### 6.2 高频追问（大白话答法）

| 评审 / 面试官可能会问                                                        | 一两句大白话答法                                                                                                                                                                                                                                                                        |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **为什么不纯 Python（如 Streamlit）或纯 TS 全栈，非要折腾双语言 Monorepo？** | 企业级产品不是 Demo 页面——工作台需要复杂的登录会话、多租户权限、看板交互和 SSE 流式体验，Next.js + TypeScript 明显更顺手；而大模型 SDK、SQLGlot、DuckDB/pandas、沙箱分析和评测工具的生态都在 Python。放到同一个 Monorepo 用契约自动生成衔接，既吃到两边最强生态，又避免多仓库联调割裂。 |
| **既然做企业级系统，为什么 M0 不直接把微服务、Temporal、K8s 一次性上齐？**   | 架构拆分是有运维、排障和事务代价的。初期业务抽象还没稳就拆十几个服务，属于典型的“过度设计”。Compass 的原则是**逻辑边界第一天就划死（独立库、禁跨导、契约通信），物理部署按证据演进**——比如长任务阶段才启用持久队列/Worker，多机扩容阶段才上 K8s。                                       |
| **数据库开了 RLS（行级安全）是不是就能彻底防住多租户越权？**                 | 绝对不是！RLS 只是数据库底层的纵深防线，表 owner 和带 `BYPASSRLS` 权限的角色会直接绕过策略，而且绝不能把 `tenant_id` 交给模型生成的 SQL 自己去设。必须配合“Web 认证层建可信身份 → 应用层实时复核权限 → 独立只读受限账号连接业务库 → Query Gateway 做 SQL AST 白名单”多层一起防。        |
| **（本课讲义思考题）用 SDD 让 AI 写方案和代码，人到底还要不要做审查？**      | **不仅要审，而且审查本身就是 AI 时代工程师的核心职责。** AI 是概率生成引擎，它写出来的方案很容易过度设计、埋下隐蔽假设，写出来的代码可能悄悄绕过权限或制造契约漂移。SDD 的精髓不是“全自动甩手掌柜”，而是把精力从手敲样板代码转移到**定义边界、设计评审、代码审查和独立验收**上。        |
| **为什么 `packages/` 目录现在基本是空的，不提前建好 `shared`/`common` 包？** | 提前建 `common` 包是 Monorepo 变“大泥球”的头号元凶——大家会把零碎逻辑全往里塞，最后改一行影响全仓缓存。Compass 定了条硬准入规则：**必须有至少 2 个独立部署的应用真实消费同一段稳定代码，才允许提取进 `packages/`**（`apps/web` 里的 UI 和 BFF 同属一个 app，不算两个）。                 |

---

## 7. 本课收尾自检（打勾就算真正学会）

- [ ] 我能用自己的话讲清“行野运动集团”的业务复杂度（全渠道、SPU/SKU 断码、履约退货分离、多租户），以及为什么传统 BI 和普通 Chat Demo 都搞不定它。
- [ ] 我能说清 Compass 为什么选择 **Autonomous First Hybrid** 混合架构和**演进式模块化单体**，并举出 3 条必须由确定性代码而不是大模型把守的红线。
- [ ] 我能不看笔记画出 `home`、`web`、`agent`、`memory` 四个应用的职责与端口，并说清为什么它们必须各自拥有独立数据库、三层账号角色和禁止跨 app 导入。
- [ ] 我明白 `pnpm setup`、`pnpm doctor`、`pnpm db:provision`、`pnpm db:migrate`、`pnpm db:seed`、`pnpm data:prepare`、`pnpm smoke` 各自干了什么，并且牢记为什么 `-F <应用短名>` 必须写在任务名后面。
- [ ] 我理解“契约单一真源”和“3 天演示库 / 111,055 单零售诊断库 / 受限只读发布库分离”的工程用意，并亲手验证过 `pnpm contracts:check` 或 `check-workspace.py` 的门禁拦截。

**当前 M0 脚手架的能力边界（心里有数，不混淆阶段）**：

- 本课交付的是可验证、可演进的**工程底座与数据准备基线**，尚未接入真实大模型 Provider、多模型路由、ReAct 执行循环、真实 OIDC 企业单点登录与高风险外部动作；
- 本课通过 `pnpm data:prepare` 导入的 `compass_retail` 是便于 DBeaver 探查和普通 SQL 练习的**扁平单文件版**（`retail_course` schema，无 RLS 与受限角色）；待第 15 课接入 Agent 真实查数时，再通过 `pnpm data:seed publish` 在本机发布带 `core` schema + RLS + `*_a_east` 受限只读角色的独立发布库。

---

**衔接下一课（第 11 课：统一 LLM Runtime 模型执行底座）**：\
现在行野运动集团的业务目标、系统边界、双语言 Monorepo 脚手架、应用库和 111,055 单零售数据都已全部就位。从第四篇第 11 课开始，我们将正式把真实大模型接进 `apps/agent`。出发前，先带着本课讲义留给你的核心思考题进入下一课：

> **构建企业级 LLM Runtime 时，到底是直接套现成第三方 Agent 框架、基于厂商 SDK 封装，还是基于原始 HTTP API 从零手写？各种方案在“统一契约、保留模型特性（Tool Calling / Reasoning / Structured Output）与长期可演进性”上该如何取舍？**
