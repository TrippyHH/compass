# Compass Home

Compass 独立产品官网与课程项目指南，包名 `@compass/home`。React 19.3 + TypeScript + Next.js 16.4 App Router，shadcn/ui（Radix）+ Tailwind CSS 4。默认由 Next.js 服务端提供页面，端口 **8101**。

[Compass Home](https://shanggqm.github.io/compass/) · [跟随开发](../../docs/guides/README.md) · [主干开发与运行](../../docs/local-development.md)

## 运行

在 Compass 根目录完成 `pnpm install --frozen-lockfile` 后：

```bash
pnpm dev -F home
# http://127.0.0.1:8101

pnpm lint -F home
pnpm typecheck -F home
pnpm test -F home
pnpm build -F home
pnpm run deploy home # 本机 Docker 部署，需先停止占用 8101 的开发服务
pnpm --filter @compass/home start
```

运行 `start` 前停止占用 8101 的开发服务。官网只需 Node.js、npm 和 pnpm，无需 uv、Python 虚拟环境或 `pnpm run setup`，不依赖数据库、API 服务、模型密钥或用户登录；根 `pnpm dev` 也会通过 Turborepo 启动它。`pnpm dev:home` / `pnpm build:home` 是上述 Turbo 命令的快捷入口。

## 页面与交互

Docker 入口先从规范源准备 public 素材，再在镜像内以 `HOME_STANDALONE=1` 构建，复制 standalone、static 和 public。默认开发/构建与静态导出入口保持原行为；部署流程见 [部署说明](../../deploy/README.md)。

| 地址                    | 内容与交互                                                                                                                                                                                          |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/assignments`          | [课程作业目录](../../docs/assignments/README.md)，按篇章列出课次、起点和提交方式，详情页从 `docs/assignments/<篇章>/README.md` 生成，与仓库共用正文。                                               |
| `/practice`             | 跟随开发总手册、逐课目录和开发环境与常见问题共用 Home 导航，解压即用的练习目录含 4 个 Skill 和 17 份 Prompt                                                                                         |
| `/resources`            | 课程资料；按课号分组，支持每课多个 HTML 产物，提供在线阅读与 HTML / Markdown 下载                                                                                                                   |
| `/`                     | 产品营销首页；绿色 GhostFibers 首屏、五步经营调查、口径与证据、决策方法、成果复用与持续跟进、企业管控及体验入口                                                                                     |
| `/product`              | 七屏纵向介绍：企业经营、商品渠道、经营挑战、岗位需求、课程情节、iframe 原型首页、Agent 挑战；右侧浮动导航、四类挑战切换、六个情节与 12 类分析案例                                                   |
| `/architecture`         | 六屏纵向介绍：架构挑战、业务数据结构、Runtime / Harness 与核心目标、架构选型、指定架构原图、Compass DataAgent 系统数据结构；业务九域与系统十二域均支持完整 Mermaid ER、表字段、缩放、拖动与按表定位 |
| `/scaffold`             | 七屏纵向介绍：技术栈、Monorepo、工程规范、研发流程、my-ai-infra、数据文件与初始化、软件环境；可展开选型 / 完整启动步骤、复制命令与排障 FAQ                                                          |
| `/course`               | V5 七篇独立 Landing 模块（11–43 课）：工程 / 算法产出地图、逐课任务、演示验收、工程补齐；搜索与 CSV 导出                                                                                            |
| `/learning`             | 六屏学习指南：授课模式、跟练手册、课前准备、随课资料、篇章作业和提交方式；准备清单本地保存                                                                                                          |
| `/prototype/index.html` | Feature 999 HTML 原型的生成分发副本                                                                                                                                                                 |

课程任务依据 V5 正式大纲第 11–43 课与课程负责人确认的工程 / 算法产出地图整理；工程补齐和可选算法单独标注，任务清单不表示后台功能已实现。产品原型使用本地合成状态，真实 Agent 能力按课程后续建设。

## 跟随开发

[HTML 总入口](public/follow-along/index.html)连接逐课目录 `/practice?page=lessons/index.html` 和开发环境与常见问题 `/practice?page=library/index.html`。每课对应 `/practice?page=lessons/lesson-24.html` 这样的独立页面，可下载 Markdown。起点和目标维护在[课程登记](../../docs/guides/lessons/lessons.json)，共用正文维护在 [Markdown 模板](scripts/lesson-guide.md.tpl)，页面使用 [阅读模板](scripts/lesson-reader.html)。改动后执行 `node apps/home/scripts/follow-along.mjs --sync`，同步逐课 Markdown、总索引及纯 Prompt 手册，检查生成差异。新课缺少上一课标签时将 baseTag 设为 null。完成标签只用于对照，课程规格固定 main 提交。

[开发环境与常见问题](scripts/guide-library.mjs)按四组展示十篇公共资料，纯 Prompt 手册从工具包目录和各编号文件生成。第 14、35、36、37 课的专项说明在 [课程资料清单](src/lib/lesson-resources.json) 的 `guide` 字段登记，与公共资料一起由 `follow-along.mjs` 生成。旧版参考页链接保留跳转。

逐课手册顶部使用高度为 100 px 的通栏 SVG 横幅，按课号生成不同的渐变、曲线和粒子，宽度随窗口变化。生成器按课号匹配[课程资料清单](src/lib/lesson-resources.json)中 ID 以 `-prototype` 结尾的原型，在「本课目标概述」下嵌入可全屏操作的预览。多份原型共用一个选择框，未登记原型的课次省略预览。

顶导「跟随开发」和课程资料第 10 课（`/resources?lesson=10&doc=follow-along`）共用同一份 [HTML 手册](public/follow-along/index.html)。开发和构建时自动从[跟课工具包](../../docs/guides/follow-along/README.md)生成配套 Markdown 和 `compass-follow-along.zip`。在 Compass 根目录运行 `node apps/home/scripts/follow-along.mjs` 刷新跟课资源，运行 `node apps/home/scripts/lesson-resources.mjs --lesson 10` 单独更新第 10 课 HTML。下载的第 10 课 HTML 可离线阅读，逐课页面和 ZIP 链接指向已发布的 Compass Home。生成文件由 Git 忽略。

## 源码与素材边界

- `src/app/`：服务端页面、统一布局、语义 Token 与响应式样式。
- `src/app/page.tsx` / `home.module.css` / `investigation.tsx`：首页七段产品叙事，以“把经营问题，追查到有据可依”为主张；服务端正文与局部五步调查 Tabs 分离，复用品牌背景、按钮、标签和全站翻屏。案例摘录来源为 Feature 999 原型 S05 / S11，明确合成数据与规划边界；课程入口收于页尾。
- `src/app/learning/`：学习指南的五屏叙事与独立 CSS Module；复用全站章节导航、翻屏、折叠与复制组件。课前清单覆盖硬件、软件、AI Coding、my-ai-infra、DBeaver、Compass 链路与最小 SDD 练习；学习打卡工具作为学员练习描述，当前页面提供准备清单。
- `src/app/architecture/decisions.tsx`：架构目标与方案图之间的三页选型说明；第一页用关系图展示 Autonomous First 的 Hybrid 主控、Plan and Execute / ReAct / Multi-agent 混合 Loop，以及下沉为 Tool / Skill 的局部 Workflow；第二页呈现业务适配、工程可控、产品扩展和持续演进四大理由。第三个 Tab 比较 Monorepo、双语言 BFF / API、FastAPI、Agent 框架与 Temporal 的收益、代价和边界；正文依据 [技术设计](../../mai-specs/999-compass-product-course-landing-app/design/TECH_DESIGN.md)，外部框架能力链接官方文档。
- `src/app/product/`：产品页的七屏内容、客户端场景切换及独立 CSS Module；企业设定来自 Feature 999 行业定义，数值演示复用原型 S05。
- `src/app/scaffold/page.tsx`：项目脚手架七屏叙事；依据 [当前应用结构](../README.md) 展示 home、web、agent、memory、worker 五个 App 的职责、端口及实施状态。Memory 为健康检查脚手架，Worker 为无 HTTP 端口的进程脚手架。Monorepo 同时标注 `tools/data-seed/` 离线数据工具与 `data/retail/` 交付数据，保持五个 App 的服务边界。Monorepo 模块说明两项选择理由：集中跨服务上下文，支持 AI 关联检索与联动修改；统一 CI/CD、工程化规范和编码规范，提高团队协同治理效率。
- `src/components/`：共享章节导航、交互模块与服务端图示；`data-scale.tsx` 展示 Feature 998 已交付诊断版的实际数据规模、库存快照及八类来源，架构与脚手架复用，数值依据 [998 正式交付记录](../../mai-specs/998-business-data-seeding-tool/IMPLEMENTATION.md#诊断增量正式交付2026-10-23)；`engineering-standards.tsx` 按代码类型、契约边界、环境数据、测试 CI/CD 四类索引十四项实际规范，覆盖五个 App 与 data-seed 离线工具，逐项列出规则、配置文件、执行命令及覆盖范围，CI/CD 包含本机五应用部署、按 App 更新、迁移顺序、健康检查与失败恢复，规范以原配置为准；`ui/` 为 shadcn CLI 安装的基础组件与本地 `Disclosure` 封装。
- `src/components/business-data.tsx` / `mermaid-diagram.tsx`：技术架构页的一屏业务结构浏览器，九个领域覆盖当前 71 表、748 字段与 247 条外键；完整字段、可空性、复合主键与唯一键、跨域引用均可查看；点击表清单放大并定位图中对应表，手机端在关系图与表清单间切换。Mermaid 按需加载，字段精简模式保留全部关系。
- `src/components/system-data.tsx` / `schema-explorer.tsx`：页尾 `#system-data` 展示系统领域总览与十二域 ER，覆盖 94 张目标系统表、1,091 字段、344 条关联（330 条外键、14 条跨服务逻辑引用），标注 M0–M5 建表阶段（M0 30 表）。与业务模块共用浏览器交互，补充通用约束、领域设计理由、表约束与 MVP 必要性，支持下载完整设计文档。数据源为 [系统设计](../../mai-specs/999-compass-product-course-landing-app/design/data-model.md)，当前状态为待评审，图中表不表示已实施。
- `src/components/development-workflow.tsx`：项目脚手架“研发流程”的两个 Tab，分别展示 SDD 八阶段及 Skill 原文直链、Feature 完整目录，以及本地启动和可复制的工程脚本。脚手架启动示例固定在 `v0.0.1`，区分 `pnpm dev -F home -F web -F agent` 基础链路、`pnpm dev` 五个应用与各应用独立启动；`pnpm smoke --memory` 额外检查 Memory 就绪，Worker 通过日志与退出状态检查。阶段与路径依据 [my-ai-infra 默认布局](../../../my-ai-infra/assets/skills/my-create-feature/template/FEATURE_LAYOUT.json)；测试规划与执行验收复用 `my-create-test-plan`，代码附录与本项目实施记录注明按需创建。
- `src/components/data-preparation.tsx`：脚手架页“数据和脚本”的三个入口，默认展示 `data/retail/` 的 4 个仓库文件与 1 个解压生成文件、Git LFS 获取、`pnpm data:prepare` 校验解压与 PostgreSQL 导入命令；另列独立 `tools/data-seed/` 业务生成器、profile、冻结素材、分析 SQL、发布配置和应用库迁移 / seed 文件。区分完整业务 SQL 与三天工程样本，生成命令写入新的本地目录。清单依据 [数据操作说明](../../docs/data-seeding.md) 和现有 CLI；大体积 SQL、压缩包及私有状态不复制到官网 `public/`，克隆仓库后通过 Git LFS 读取正式数据包，生成器供需要重建数据的读者使用。
- `src/lib/content.ts`：页面使用的产品与脚手架结构化内容；业务与架构事实以 Feature 999 和当前工程为依据。
- `src/lib/course-map.ts`：课程页唯一展示数据，按 V5 第四至第十篇组织 33 课的工程与算法产出、4 组工程补齐、前置依赖、演示与验收；派生 74 条任务记录供页面、搜索与 CSV 共用。模块名为建设任务名，不承诺服务拆分或实施状态。课程范围仍以 [V5 正式大纲](../../../../../course/curriculum/v5/course_outline.md) 为准。
- `src/app/course/page.tsx` / `course.module.css`：全景入口、七篇独立纵向 Landing 模块及搜索导出区；复用 StoryPage、Tabs、Disclosure、Accordion 与全站翻屏。`src/components/course-explorer.tsx` 搜索全部模块、Prompt、策略和验收内容，组合篇章与产出类型筛选，导出当前结果。
- `scripts/prepare-assets.mjs`：在 dev / build 前从 Feature 999 的 `design/prototype/` 生成 `public/prototype/`，从 `context/dataagent-tech-stack/visuals/system-architecture.png` 生成 `public/resources/system-architecture.png`。同时调用 `scripts/business-schema.mjs`，从 [998 技术设计](../../mai-specs/998-business-data-seeding-tool/design/TECH_DESIGN.md) 及其唯一结构源 [business-schema.sql](../../mai-specs/998-business-data-seeding-tool/design/business-schema.sql) 派生 `public/resources/business-schema.json`；不访问数据库。分发副本不进入课程仓库；Turborepo 构建与测试输入包含对应源文件，SQL 新增未分域的表会阻止素材生成。
- `tests/content.test.mjs`：验证页面与场景链接；`tests/course-map.test.mjs` 验证 11–43 课覆盖、任务契约、补充能力、组合查询与 CSV。`tests/business-schema.test.mjs` 验证全表/字段/外键覆盖、复合键基数、增量表归属及结构解析失败保护。
- `scripts/system-schema.mjs` 从系统设计的领域章节、Mermaid 与表说明派生 `public/resources/system-schema.json`；`prepare-assets.mjs` 同时分发 `system-data-model.md`。支持表格对齐空白和显式/简写 REF，简写目标必须来自唯一 ER 关系；字段、表、引用和领域无法解析时构建失败；`tests/system-schema.test.mjs` 验证全量覆盖、复合租户引用、可空/一对一基数与失败保护。源文档纳入 Turbo 构建/测试输入，JSON 和文档下载副本仍为忽略的派生产物。
- `react-bits.lock.json`：所安装 GhostFibers 注册表源码的 SHA-256；用户指定 JS-CSS 版本通过 TS 客户端组件使用。第三方许可见 [licenses/react-bits.md](licenses/react-bits.md)。本地只将 ref 更新移入 effect，以兼容当前 React 检查。

统一墨绿 `#1c5145`、暖白 `#f8f9f6` 与浅绿 `#dceab8`。叙事标题使用系统宋体，正文使用系统无衬线；没有远程字体依赖。导航在滚动距离超过自身实际高度后切换为半透明玻璃，回到阈值以内恢复实色；桌面与手机分别按 80 px、68 px 的当前高度触发。产品、技术架构、脚手架和学习指南页采用一屏一个主题的纵向叙事，共用 `components/story-page.tsx` 的右侧圆点导航；工程两页的图示与排版由 `engineering-story.module.css` 维护。课程页采用同样的逐屏叙事，每篇有独立锚点与任务视图，完整任务查询收于页尾；学习指南按授课、准备、资料、作业与提交顺序阅读，长清单与展开内容可自然增高。动画支持 Reduced Motion；首页背景可以暂停，不可见时停止渲染，无 WebGL 时保留渐变背景和全部正文。

全站页面通过 `components/page-scroll.tsx` 共用滚轮翻屏：一次连续滚轮或触控板手势只前进 / 后退一屏，惯性尾段不连跳；普通章节落在导航下沿，超出一屏的内容按视口逐段翻阅，展开内容始终可读。切换约 640 ms，标题与正文使用不同位移形成视差；锚点与右侧圆点导航使用同一动效。表格、滚动面板、ER 图和 iframe 保留原生交互，表单与对话框不触发翻屏。键盘翻屏即时完成，Reduced Motion 关闭位移与视差，触摸滑动保持原生。路由切换、缩放或触摸介入会取消当前动画；不锁定文档高度，页脚和浏览器查找仍可访问。手势与长章节边界由 `tests/screen-scroll.test.mjs` 验证。

按钮统一采用项目定义的 ghost：`Button` 默认使用 `variant="ghost"`；标签页、筛选、步骤选择和折叠触发器复用 `ghost-control`。默认透明背景并保留 1 px 实线边框，浅色区域使用 `--ghost-border: #789181`，深色区域使用 `#86a38b`；hover 加深边框并以鼠尾草绿 → 浅青绿的邻近色渐变淡入。深色区域通过 `data-ghost-theme="dark"` 或现有深色容器继承对应 Token。选中项使用文字同色边框和下划线标记，键盘焦点使用独立描边，禁用项保留边框并降低整体透明度，Reduced Motion 关闭按压缩放。折叠组件的边框由外层容器绘制，标题保留相同的文字、渐变反馈与焦点配色，具体规则见下文。该规范只作用于 home 页面，独立原型及 iframe 内样式保持原样。

## 展开折叠组件规范

独立的补充内容使用 [Disclosure](src/components/ui/disclosure.tsx)，任务列表和 FAQ 使用 [Accordion](src/components/ui/accordion.tsx)。二者共用 [globals.css](src/app/globals.css) 的 `disclosure` 样式契约；原生 `details` 保留服务端页面在脚本加载前的展开能力，Radix 保留分组和键盘导航。

| 项目       | 统一规则                                                                                                                    |
| ---------- | --------------------------------------------------------------------------------------------------------------------------- |
| 容器       | 单层 1px `--ghost-border` 边框；`--disclosure-radius` 引用全局 10px 圆角；列表项间距 `--disclosure-gap: 12px`               |
| 标题与正文 | 共用 `--disclosure-inset: 20px` 左右留白；手机端 16px；正文上留白 16px、下留白 20px                                         |
| 标准密度   | 标题至少 56px 高，上下留白 16px、字号 14px；用于独立说明、任务列表与 FAQ                                                    |
| 紧凑密度   | `density="compact"`，标题至少 44px 高、上下留白 11px、左右 16px、字号 12px；用于会话预览及工程规范内嵌说明                  |
| 展开状态   | 保留完整外框，标题使用浅色渐变，正文顶部一条分隔线；统一右侧 16px 下箭头，展开后转向上方                                    |
| 交互       | 整行可点击；键盘焦点内缩描边；长标题换行且箭头不压缩；折叠标题按压时保持尺寸；键盘切换即时生效，Reduced Motion 关闭箭头运动 |
| 窄屏       | 任务编号和范围标签在首行，标题与课次各占一行；任务详情、会话证据转单列；数据表格在自身容器内处理溢出                        |

页面只负责外部间距和正文排版，不重写触发器的 padding、边框、圆角或箭头。需要分栏的展开正文放入子容器；`contentClassName` 只用于正文布局。新增折叠项直接复用上述组件，不在页面编写独立的 `summary.ghost-control`。

覆盖首页分析过程与依据、产品案例、架构数据规模、脚手架选型与启动步骤、工程规范、课程任务与统计、学习及排障 FAQ。

## GitHub Pages

[Compass Home](https://shanggqm.github.io/compass/) 由 [Home Pages workflow](../../.github/workflows/home-pages.yml) 发布。推送到 `main` 后自动构建，也可以在 Actions 中手动运行 Deploy Compass Home。工作流从 GitHub Pages 读取站点路径，通过 `NEXT_PUBLIC_HOME_BASE_PATH` 传给静态构建，发布 `apps/home/out/`。

## 静态预览分发

```bash
pnpm --filter @compass/home build:static
```

静态导出写入 `out/`，会刷新 `.next/` 构建状态；切回服务端运行前重新执行 `build`。默认 `build` / `start` 仍是 Next.js 服务端模式。Sites 项目 ID 仅维护在 [.openai/hosting.json](.openai/hosting.json)，已有 ID 必须复用。静态预览不改变产品后端部署方式。

Sites 使用课程 `work/` 下隔离的发布副本，只包含此 App、必要原型与架构图源文件；`reference/` 保存这些发布素材快照，其中 `reference/business-data/` 必须包含同版本的 `TECH_DESIGN.md` 和 `business-schema.sql`，`reference/design/data-model.md` 必须包含当前系统设计；常规工作区继续读取 Feature 原件。发布副本的 build 脚本调用 `build:static`，原始源码不在发布副本中编辑。

需求与验收见 [Feature 999 PRD](../../mai-specs/999-compass-product-course-landing-app/spec/PRD.md#21-home-官网首版)，实现方案见 [home App 设计](../../mai-specs/999-compass-product-course-landing-app/design/home-app-design.md)，验证见 [home 验收记录](../../mai-specs/999-compass-product-course-landing-app/test/home-verification.md)。

## 架构选型配图

Agent 决策权标签页使用 `public/resources/agent-authority-architecture.png`，由内置 image-gen 生成，支持打开原图查看。配图采用暖白、浅绿和深绿，呈现自主主控、混合 Agent Loop、下沉为 Tool / Skill 的局部 Workflow 及工程约束。

四大理由的装饰图为同目录下 `architecture-reason-{exploration,guardrails,reuse,evolution}.png`，分别表达动态探索、工程保障、能力复用和持续演进，均由内置 image-gen 生成。理由正文通过语义化 strong 与浅绿底色突出关键判断。

## 正文强调规范

全站复用 `src/app/globals.css` 的两级强调，使用语义化 `<strong>`，允许自然换行，背景随每行文字连续绘制：

- 弱强调：`className="emphasis-weak"`，主色文字、650 字重、浅绿局部渐变底色；用于辅助术语、次级要点。
- 强强调：`className="emphasis-strong"`，主色至深绿渐变背景、白色文字、700 字重、轻微圆角与内边距；用于关键判断、核心结论。正文建议每段一处短语，避免整段高亮。

四大选型理由的核心判断采用强强调。强调保持正文行内排版，无交互与悬停效果。

## 课程资料维护

“课程资料”栏目位于 `/resources`，左侧按课号（第 2 课、直播第 2 课及第 07–37 课）呈现可折叠的课程树，点击子项后右侧 iframe 加载对应 HTML。阅读地址使用课号和文档 ID，例如 `/resources?lesson=15&doc=technical-design`，支持直接打开、刷新和浏览器前进后退。无课号时默认打开首个已登记课次，已知课号下省略或填错文档 ID 时打开该课首份文档。常规阅读资料的索引真源为 [lesson-resources.json](src/lib/lesson-resources.json)，每课的 `artifacts` 数组可登记多个 HTML 产物；每项记录稳定 ID、展示标题、Compass 根目录下的源路径和访问地址，需要附带静态图片等依赖时可通过 `assets` 数组同步分发。

交互资料在 [interactive-resources.ts](src/lib/interactive-resources.ts) 登记，由 [分发脚本](scripts/interactive-resources.mjs) 构建。第 2 课 [架构选型工具与 Skill](../../docs/assets/lesson-02/agent-architecture-composer/README.md) 由 Home 使用 Node.js 打包。直播第 2 课 [Jev 与决策 AI](../../docs/assets/live-02/jev-playground/README.md) 使用独立的 npm 锁文件，首次构建或依赖变化时自动安装。Home 提供站点、原理实验、代码附件和浏览器直连模式，本地代理运行方式见 [Playground 说明](../../docs/assets/live-02/jev-playground/playground/README.md)。两个入口分别为 `/resources?lesson=2&doc=composer` 和 `/resources?lesson=live-2&doc=overview`。

第二篇 AI Coding 篇的 HTML 资产统一保存在 `docs/assets/ai-coding/`，包括第 07 课「企业级 AI Coding 之法」（方法论导航、SDD、CE、Verify、Skill）、第 08 课「企业级 AI Coding 之术」（实战经验导航与 6 个专题及主题配图）和第 09 课「企业级 AI Coding 之器」（五种 SDD 脚手架日常开发流程对比）；分发脚本按源路径解析嵌套相对链接（如 `../index.html`、`../ce/method.html`），并移除未发布的相对 Markdown 链接。

当前第 11、12 课使用 `TECH_DESIGN.compact.html`；第 13–20 课使用各自 `design/TECH_DESIGN.html` 的学员阅读版。第 21–23 课分别收录 Context Runtime 与 PromptOps、企业经营语义层与零售语义资产、Agentic Search 与华东 GMV 向量检索案例。设计与 HTML 继续在对应 Feature 维护。`dev` / `build` 通过 [lesson-resources.mjs](scripts/lesson-resources.mjs) 将登记文件同步到 `public/resources/lessons/<课号>/<产物>.html`，生成文件不提交 Git。新增产物时同步登记 `turbo.json` 的 build / test 源文件输入，确保更新后刷新构建缓存。

第 16 课的技术方案与第 22 课的「零售语义资产 · 设计详解」均提供 HTML 在线阅读和 Markdown 下载。构建按索引中的 `markdown` 配置原样复制源文件。第 23 课只收录「Agentic Search · 主技术方案」和「知识库检索 · 技术方案」，均提供 HTML 阅读和 Markdown 下载。代码设计、引用校验与课堂数据保留在 Feature 中。单课同步按资源清单清理该课已退出的 HTML / Markdown 副本，并将未发布专题的链接转为文字。单独刷新该课可运行 `node apps/home/scripts/lesson-resources.mjs --lesson 23`。样式与分发要求见[技术方案 HTML 阅读规范](../../docs/ui-style-guide.md#技术方案-html-阅读版)。第 22 课入口为 `/resources?lesson=22&doc=retail-semantic-assets`。

隔离的 Sites 发布副本在 `reference/lessons/<课号>/` 提供已登记的 HTML 和 Markdown；缺少登记文件时构建会报错。本机 Docker 部署沿用部署入口预先准备 public 素材的流程。页面采用占满导航下方视口的文档阅读布局，隐藏站点页脚，不参与滚轮翻屏；目录与正文独立滚动，窄屏可收起目录，工具栏提供新窗口打开与下载。分发时隐藏 HTML 自带的整条顶部栏（Logo、页内导航及工具），并收紧锚点滚动留白；保留正文、图表、代码交互与离线能力。Feature 原始文件保持原样。

第 12 课另收录“意图分类体系定义”，源文件为 [INTENT_TAXONOMY.html](../../mai-specs/992-lesson-12-multi-model-routing/design/INTENT_TAXONOMY.html)，访问地址为 `/resources/lessons/12/intent-taxonomy.html`。与技术方案并列，沿用顶部栏隐藏规则，保留场景表筛选和代码复制。

第 17–20 课收录混合 Workflow、统一工具执行与 Sandbox、完整运行持久化、异步 Run 与 Worker 接管的技术方案。第 19 课同时收录 `HITL_DESIGN.html` 人工确认增量方案；分发脚本将同课已登记文档的相对链接转换为 home 访问地址，支持主方案与增量方案互跳。

第 24 课「动态上下文选择与压缩」提供离线 HTML 和 Markdown，入口为 `/resources?lesson=24&doc=technical-design`。维护本课后从仓库根目录重建阅读版：

```sh
node scripts/course-design/reader.mjs mai-specs/972-lesson-24-context-selection-compression/design/document/edition.json
node apps/home/scripts/lesson-resources.mjs --lesson 24
```

第 25 课「长任务上下文治理」提供[主技术方案](/resources?lesson=25&doc=technical-design)与[提示词和工具设计](/resources?lesson=25&doc=prompt-design)，两份阅读页均附 Markdown。

第 26 课「ContextOps 与上下文安全体系」提供[技术方案](/resources?lesson=26&doc=technical-design)，阅读页附 Markdown 下载；维护后可通过 `node apps/home/scripts/lesson-resources.mjs --lesson 26` 单课刷新。

第 27 课「内建工具体系诊断与场景化动态组装」提供[主技术方案](/resources?lesson=27&doc=technical-design)、[工具契约对照详单](/resources?lesson=27&doc=tool-contracts)与[新旧工具体系 20 题实测报告](/resources?lesson=27&doc=tool-benchmark-report)，三份阅读页均附 Markdown 下载；代码设计附录保留在 Feature 中，可通过 `node apps/home/scripts/lesson-resources.mjs --lesson 27` 单课刷新。

第 28 课「轻量插件市场、云端 MCP 接入与 Tool Search」提供[技术方案](/resources?lesson=28&doc=technical-design)，阅读页附 Markdown 下载；可通过 `node apps/home/scripts/lesson-resources.mjs --lesson 28` 单课刷新。

第 32 课「Memory 分层架构与独立服务边界」提供[技术方案（Walking Skeleton）](/resources?lesson=32&doc=technical-design)，阅读页附 Markdown 下载；分发脚本自动同步 `mai-specs/_design/` 至 `public/resources/_design/`，可通过 `node apps/home/scripts/lesson-resources.mjs --lesson 32` 单课刷新。

第 33 课「分层记忆抽取与存储架构」收录[技术方案](/resources?lesson=33&doc=technical-design)、[分层记忆体系与抽取规范](/resources?lesson=33&doc=memory-taxonomy)、[个人记忆产品设计](/resources?lesson=33&doc=product-design)和[交互原型](/resources?lesson=33&doc=ui-prototype)。前三项附 Markdown 原稿。技术方案和抽取规范页头可分别展开[架构总览图](/resources/lessons/33/compass-memory-four-stages.png)和[实现详图](/resources/lessons/33/compass-memory-four-stages-detailed.png)。下载的 HTML 内含图表与样式，原型使用本地演示数据。

第 33 课的编辑源保存在 [Feature 963](../../mai-specs/963-lesson-33-memory-write-pipeline/BRIEF.md)。更新原稿后，在 Compass 根目录运行：

```sh
node mai-specs/963-lesson-33-memory-write-pipeline/design/document/render.mjs
node apps/home/scripts/lesson-resources.mjs --lesson 33
```

第 34 课「多源记忆的自适应检索与应用」提供[技术方案](/resources?lesson=34&doc=technical-design)和[四层评测报告](/resources?lesson=34&doc=evaluation-report)。报告与[独立批次数据](/resources/lessons/34/retail-960-paired.json)由 960 的 test 目录维护，历史批次单列。阅读页附 Markdown 下载与完整架构图（[PNG](/resources/lessons/34/architecture-complete.png)、[SVG](/resources/lessons/34/architecture-complete.svg)）；分发脚本自动同步 `mai-specs/_design/` 至 `public/resources/_design/`，可通过 `node apps/home/scripts/lesson-resources.mjs --lesson 34` 单课刷新。

第 35 课「MemoryOps：记忆可观测管理、评测调优、演化与遗忘」默认打开[技术方案](/resources?lesson=35&doc=technical-design)，附 Markdown 原稿。可在[记忆运维台交互原型](/resources?lesson=35&doc=ui-prototype)中用模拟数据查看记忆资产、追踪调用和处理异常，也可阅读 [SDD 复盘](/resources?lesson=35&doc=sdd-retrospective)。方案和原型均可下载为单文件 HTML 离线使用。运行 `node apps/home/scripts/lesson-resources.mjs --lesson 35` 可单独刷新本课资料。

技术方案按[总体分层架构图](/resources/lessons/35/memoryops-architecture.svg)讲解六个环节的观测上报、JEV 的两处判别和三层指标。Markdown 使用同目录的 `memoryops-architecture.svg`，离线版内嵌同一张图。修订时保持 `design/document/guide.md` 的首个 `diagram-svg` 图块与 SVG 一致，先在仓库根运行 `node scripts/course-design/reader.mjs mai-specs/961-lesson-35-memoryops-self-evolution/design/document/edition.json` 生成阅读版，再刷新本课资料。

第 36 课「Agent 评测体系设计——从行业基准到全应用评测选点」默认打开 [EvalOps 评测工厂技术方案](/resources?lesson=36&doc=technical-design)，另有[评测特征分层与选型](/resources?lesson=36&doc=features)和[候选样本库与特征字典交互原型](/resources?lesson=36&doc=ui-prototype)。[EvalOps 取样与复验](/resources?lesson=36&doc=practice-guide)串联运行入库、特征筛选与撤权检查。三份 HTML 均可单独下载离线使用，前两份附 Markdown，另提供[工厂架构矢量图](/resources/lessons/36/EVALOPS_FACTORY.svg)。

从 Compass 根目录运行 `node apps/home/scripts/lesson-resources.mjs --lesson 36` 刷新技术方案、特征说明和原型。联调手册由 `node apps/home/scripts/follow-along.mjs` 生成。分发器按 `inlineAssets` 清单将两份样式、Logo 和四个脚本嵌入原型，脚本顺序沿用原型页面。隔离发布副本使用已内嵌依赖的 `ui-prototype.html`。编辑源和阅读版生成入口见[第 36 课技术方案](../../mai-specs/959-lesson-36-agent-eval-design/design/reading/README.md)与[特征设计](../../mai-specs/959-lesson-36-agent-eval-design/spec/document/README.md)。

第 37 课从[评测集技术方案](/resources?lesson=37&doc=technical-design)开始。[借助 AI 构建评测集](/resources?lesson=37&doc=ai-dataset-guide)以首批 7 道题为例，附开发时使用的 18 条关键 Prompt。两份资料都提供离线 HTML 和 Markdown 下载。打开[评测集与金标准原型](/resources?lesson=37&doc=ui-prototype)可用模拟题目练习独立作答和复核，实际导入、签认与版本重载见[评测集构建与复验](/resources?lesson=37&doc=practice-guide)。

原型的样式、标志、字典和脚本按页面引用顺序内嵌，离线图表使用原型自带的 SVG。运行 `node apps/home/scripts/lesson-resources.mjs --lesson 37` 刷新课程资料。修改联调手册或跟课登记后，用 `node apps/home/scripts/follow-along.mjs --sync` 同步跟课页与工具包。
