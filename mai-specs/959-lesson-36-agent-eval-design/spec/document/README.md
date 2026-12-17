# 第 36 课评测特征阅读版

[打开独立 HTML](../FEATURES.html) · [特征定义](../FEATURES.md) · [接入前评审](../FIELD_REVIEW.md)

[阅读稿](guide.md)维护选型说明和看板示例。[生成器](build.mjs)从原文提取八道例题，核对四档数量和 20 个核心字段，并从 [Web 注册表](../../../../apps/web/src/contracts/evalops-registry.ts)读取字段、规则、使用能力与固定选项。试算数据仅在本页使用。离线文件无需访问工作区。

从 Compass 根目录用 Node 24 重建。生成器使用项目的 my-design-to-html 离线渲染器、Chromium 和[课程阅读器](../../../../scripts/course-design/reader.mjs)，将分层导航、例题、试算及检索索引一起写入同名 HTML。

```sh
node mai-specs/959-lesson-36-agent-eval-design/spec/document/build.mjs
node .agents/skills/my-design-to-html/scripts/check-html.mjs mai-specs/959-lesson-36-agent-eval-design/spec/FEATURES.html --report-dir work/evalops-features-qa
```

重建后在桌面宽度与 390 px 下切换四档和 P0 的两种分组。用键盘打开字段详情并按 Esc 返回，检索字段路径，切换前两道例题核对歧义变化。试算区分别检查无样本、全部不适用、已知数超过适用数和重置。
