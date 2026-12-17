# 配套站维护规则

适用仓库根规则。先读 [README.md](README.md) 与 [设计契约](design-system/BXY_DESIGN_SYSTEM.md)。负责人已要求 React 架构、浅色界面与极简交互，此处替代旧橙黑 HTML 规范。

- React 页面在 `src/`，阅读正文在 `content/*.md`。禁止编辑 `dist/`、新建第二套静态页面或复制公共外壳。
- JSON tokens 是语义来源，`src/theme.css` 导入 CSS 适配。更改项目变量后运行 `node scripts/tokens.mjs`。
- 复用 shadcn/ui + Radix 交互与 Material Symbols Rounded；不得混入其他图标库。图表用 ECharts，空间视图用 Three.js 并延迟加载。
- 保留稳定 URL、锚点、代码文本、引用与下载附件。源码与静态产物通过构建关联；相对资源发布在站点根路径。
- 课程名为“企业级Agent工程架构实战营”。范围遵循获批大纲；示例、厂商披露和真实实测须清楚区分。
- 删除重复说明、装饰眉题和伪指标，保留必要标签、错误恢复、数据单位及证据边界。
- 密钥不写进源码、HTML、日志或测试报告。UI 验证使用隔离配置；禁止向真实历史追加测试数据。
- 修改后 `npm run build && npm test`，检查 1440/1280/768/390/375 宽度、键盘焦点、减少动态效果、无脚本阅读和失败状态。
- 交付清单变化时同步本课 README、manifest 与 production/README.md。
