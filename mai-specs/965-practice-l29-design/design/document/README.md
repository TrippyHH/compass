# 第 29 课技术方案离线 HTML 生成说明

本目录存放第 29 课（Feature `967-lesson-29-skill-loader-attribution-skill`）两份离线课程阅读版 HTML 的编辑源与配置，遵循 [Compass 技术方案 HTML 阅读规范](../../../../docs/ui-style-guide.md#技术方案-html-阅读版) 与 `my-design-to-html` 契约。

## 源文件与产物映射

| 配置入口 | 权威源方案 | 代码/资产引用源 | 阅读编辑源 | 生成产物 |
|---|---|---|---|---|
| `edition.json` | [`../TECH_DESIGN.md`](../TECH_DESIGN.md) | [`../CODE_DESIGN.md`](../CODE_DESIGN.md) | `guide.md` | [`../TECH_DESIGN.html`](../TECH_DESIGN.html) |
| `tuning-edition.json` | [`../SKILL_SOP_AND_TUNING.md`](../SKILL_SOP_AND_TUNING.md) | [`../SKILL_SOP_AND_TUNING.md`](../SKILL_SOP_AND_TUNING.md) | `tuning-guide.md` | [`../SKILL_SOP_AND_TUNING.html`](../SKILL_SOP_AND_TUNING.html) |

## 重建与离线检查命令

在 Compass 仓库根目录（`learner-kit/code/compass`）执行：

```bash
node scripts/course-design/reader.mjs mai-specs/967-lesson-29-skill-loader-attribution-skill/design/document/edition.json
node scripts/course-design/reader.mjs mai-specs/967-lesson-29-skill-loader-attribution-skill/design/document/tuning-edition.json

node .agents/skill/my-design-to-html/scripts/check-html.mjs \
  mai-specs/967-lesson-29-skill-loader-attribution-skill/design/TECH_DESIGN.html \
  --report-dir work/967-html-qa/tech-design

node .agents/skill/my-design-to-html/scripts/check-html.mjs \
  mai-specs/967-lesson-29-skill-loader-attribution-skill/design/SKILL_SOP_AND_TUNING.html \
  --report-dir work/967-html-qa/skill-tuning
```
