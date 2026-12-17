# 第 36 课技术阅读版

[离线 HTML](../TECH_DESIGN.html) · [技术方案](../TECH_DESIGN.md) · [埋点规范](../../spec/INSTRUMENTATION.md) · [特征字典](../../spec/FEATURES.html)

从 Compass 根目录用 Node 24 运行本课生成器和离线检查。生成环境沿用 my-design-to-html 渲染器的本地依赖及 Chromium。

```sh
node mai-specs/959-lesson-36-agent-eval-design/spec/sync-registry.mjs --check
node mai-specs/959-lesson-36-agent-eval-design/design/reading/build.mjs
node .agents/skills/my-design-to-html/scripts/check-html.mjs mai-specs/959-lesson-36-agent-eval-design/design/TECH_DESIGN.html --report-dir work/lesson36-architecture/qa
```

[第九篇全景图](../EVALOPS_FACTORY.svg)、窄屏节点和逐题示例共用[工厂架构定义](factory.mjs)。[阅读稿](../READING.md)中的图名引用[矢量图与手机说明](figures.mjs)。[本课生成器](build.mjs)按 [edition.json](../edition.json) 组合图文，调用[课程阅读器](../../../../scripts/course-design/reader.mjs)，将四级标题变为可检索的折叠项，并内嵌样式及交互。维护正文时同步核对[样本结构](../../spec/CASE_SCHEMA.md)和[双指标用例](../../../../apps/agent/tests/test_evalops_metrics.py)。

[Case 字段说明](case-model.mjs)读取 [0011 建表](../../../../apps/web/db/main/migrations/0011_evalops.sql)、[0012 生成列](../../../../apps/web/db/main/migrations/0012_evalops_search.sql)与 [v2 契约](../../spec/schema/case-v2.schema.json)。ER 图与列清单共用同一组列名、类型、生成路径。快照字段按契约分组，构建时检查每条生成路径和字段说明。

重建后分别在桌面和 390 px 下打开文件。从总图选择模块，核对输入、产出与示例，沿“从报告回查”返回原始提问。检索 `query_forbidden` 并回车，核对取值规则已展开。检查两个数据库的 ER 图、放大和下载、报文复制与目录跳转。
