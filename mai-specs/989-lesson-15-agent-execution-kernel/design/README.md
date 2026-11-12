# 第 15 课技术方案

- [技术方案](TECH_DESIGN.md)与[代码附录](CODE_DESIGN.md)。
- [流式协议与运行命令](STREAM_PROTOCOL.md)、[Python 类型与编码器](stream-reference/stream_contract.py)、[TypeScript 解码、攒包及转译](stream-reference/stream.ts)。
- [HTML 阅读版](TECH_DESIGN.html)使用第 14 课的浅底绿色模板。[阅读文稿](document/guide.md)保存章节与文件清单，三张 Agent Runtime 类型图引用技术方案原文，[生成配置](document/edition.json)引用代码附录中的完整片段。

在 Compass 根目录执行以下命令重建和检查阅读版。

```bash
node .agents/skills/my-design-to-html/scripts/render.mjs mai-specs/989-lesson-15-agent-execution-kernel/design/document/edition.json
pnpm exec prettier --write --ignore-path /dev/null mai-specs/989-lesson-15-agent-execution-kernel/design/TECH_DESIGN.html
node .agents/skills/my-design-to-html/scripts/check-html.mjs mai-specs/989-lesson-15-agent-execution-kernel/design/TECH_DESIGN.html --report-dir work/lesson-15-design/html-qa
```
