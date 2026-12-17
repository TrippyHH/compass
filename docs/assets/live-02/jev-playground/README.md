# 直播课 02 配套站

状态：`review`。2026-10-29 按负责人要求，将整站迁移为浅色 React 界面。课程为 **企业级Agent工程架构实战营**。阅读正文维护在 Markdown，构建时预渲染 HTML；交互由 React 接管。保留原有公开 URL、章节锚点、59 段教学代码与全部示例附件。

## 启动与验证

需要 Node.js 22.12+。在本目录执行：

```sh
npm ci
npm run build
npm test
npm start
```

打开 [课程首页](http://127.0.0.1:8787/)。开发时另外运行 `npm run dev`，Vite 将 `/api` 转发到本机 8787 服务。端口可通过 `JEV_PLAYGROUND_PORT` 设置；变更后同步 `vite.config.js` 的开发代理。

正式静态分发单元为构建后的 `dist/`，通过 HTTP 服务访问，不能双击源码 HTML。阅读正文无需 JavaScript，交互实验需要脚本。`npm start` 仅服务 `dist/` 与受限 API，不暴露源码和本机私有文件。

## 内容与路由

| 页面 | 稳定 URL | 唯一编辑源 |
|---|---|---|
| 首页 | `/index.html` | [src/Home.jsx](src/Home.jsx) |
| API 对照 | `/topics/api-comparison.html` | [content/api-comparison.md](content/api-comparison.md) |
| 应用场景 | `/topics/applications.html` | [content/applications.md](content/applications.md)、[图表数据](content/application-charts.json) |
| 调优方法 | `/topics/tuning.html` | [content/tuning.md](content/tuning.md) |
| Playground | `/playground/` | [src/Playground.jsx](src/Playground.jsx)、[运行控制](src/hooks/usePlayground.js)、[领域逻辑与说明](playground/README.md) |
| 原理实验室 | `/decision-output-lab/index.html` | [src/Lab.jsx](src/Lab.jsx)、[教学模型](decision-output-lab/README.md) |
| 组件示例 | `/components.html` | [src/Components.jsx](src/Components.jsx) |

原理实验室的 `index-light.html` 保留为同一浅色页面。概念与演进、趋势与行动仍是筹备内容，没有虚构文章或空链接。

## 维护边界

- `src/`：公共导航、阅读外壳、工具页面、React 组件和主题入口。shadcn/ui + Radix 提供弹窗、焦点管理、Tabs、表单和进度组件。
- `content/`：三篇正文、目录登记与应用图表数据。事实和引用继续追溯 [研究索引](../../research/synthesis.md)，本轮仅迁移呈现，未重新核验厂商文档。
- `design-system/`：[项目契约](design-system/BXY_DESIGN_SYSTEM.md)、JSON tokens 与 CSS 适配；[设计入口](design-system.md)仅索引这份契约。
- `public/downloads/`：原 API 页内嵌附件独立保存；`public/images/fixtures/`：原嵌入图片。`images/applications/` 原始证据图保持不变。
- `playground/`：保留原请求契约、调度、流式解析、历史聚合、本机服务与测试；不另建 UI 副本。
- `decision-output-lab/`：教学模型、五种机制说明和纯函数测试；交互仅维护在 React 中。
- `scripts/`：tokens 适配与预渲染。`test/`：原代码哈希、章节锚点与全站静态链接的回归检查。
- `templates/article.md`：新专题的 Markdown 骨架。添加正文后登记 `content/catalog.json`、首页入口与 `scripts/prerender.mjs` 路由。
- `dist/`、`.ssr/`、`node_modules/` 为可重建输出，均不提交。停止维护旧 HTML/CSS/JS 展示层，备份保存在仓库忽略的 `work/` 中。

## 数据与测试

密钥和历史继续使用原固定目录，见 [Playground 说明](playground/README.md)。浏览器只读取密钥保存状态。改版不会迁移或覆盖用户凭据、历史文件。

`npm test` 覆盖领域逻辑、转发边界、SSE、独立串行任务、取消、增量持久化，以及预渲染的原代码完整性与链接。图表使用 ECharts；原理实验室的可选空间流程使用 Three.js，展开后才加载。真实模型表现由用户填入密钥后实测；UI 回归使用独立测试目录与模拟响应，不混入真实历史。

设计与验收记录：[设计契约](design-system/BXY_DESIGN_SYSTEM.md)、[站点改版 QA](../../qa/site_redesign.md)。

2026-11-01：首页首屏更新为单标题、单入口与神经网络信号动画。实现见 `src/components/NeuralSignal.jsx` 与 `neural-renderer.js`；支持暂停、减少动态、后台／离屏停止及静态降级。
