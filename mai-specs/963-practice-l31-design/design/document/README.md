# 第 31 课技术方案离线阅读版生成说明

- 主方案源文档：[../TECH_DESIGN.md](../TECH_DESIGN.md)
- 代码设计附录源文档：[../CODE_DESIGN.md](../CODE_DESIGN.md)
- 需求规格来源：[../../spec/PRD.md](../../spec/PRD.md)

## 重建命令

在 Compass 仓库根目录执行：

```bash
node scripts/course-design/reader.mjs mai-specs/965-lesson-31-enterprise-mcp-gateway/design/document/edition.json
node scripts/course-design/reader.mjs mai-specs/965-lesson-31-enterprise-mcp-gateway/design/document/code-edition.json
```

离线自检命令：

```bash
node .agents/skills/my-design-to-html/scripts/check-html.mjs mai-specs/965-lesson-31-enterprise-mcp-gateway/design/TECH_DESIGN.html --report-dir work/design-preview/965-tech-qa
node .agents/skills/my-design-to-html/scripts/check-html.mjs mai-specs/965-lesson-31-enterprise-mcp-gateway/design/CODE_DESIGN.html --report-dir work/design-preview/965-code-qa
```
