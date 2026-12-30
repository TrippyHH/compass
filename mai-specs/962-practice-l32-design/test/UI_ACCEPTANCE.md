# TC-06 记忆入口验收

2026-12-30 以 [Playwright 浏览器用例](../../../apps/web/tests/e2e/memory-navigation.spec.ts) 在隔离 Web 副本、真实教学库和本机 8132 端口复验。最终 5 项通过，用时 54.3 秒。使用桌面 1440 × 1000 和手机 390 × 844 两档视口。

| 角色和路径                             | 结果                                                | 桌面                                       | 窄屏                                      |
| -------------------------------------- | --------------------------------------------------- | ------------------------------------------ | ----------------------------------------- |
| 业务成员 `/settings/memory`            | 显示我的记忆和 L33，访问治理地址未得到管理占位内容  | [截图](evidence/1440-analyst-memory.png)   | [截图](evidence/390-analyst-memory.png)   |
| 管理员 `/settings/memory`              | 从个人菜单进入，刷新保留 L33 提示                   | [截图](evidence/1440-admin-memory.png)     | [截图](evidence/390-admin-memory.png)     |
| 管理员工作区 `admin/memory/memories`   | 分组默认页为记忆治理，标明 L35                      | [截图](evidence/1440-admin-memories.png)   | [截图](evidence/390-admin-memories.png)   |
| 管理员工作区 `admin/memory/candidates` | 仅有治理和候选两页签，候选刷新保留选中态及 L33 提示 | [截图](evidence/1440-admin-candidates.png) | [截图](evidence/390-admin-candidates.png) |

使用 Tab、方向键与回车切换并返回，窄屏先展开导航。说明文本位于视口内，页面无横向溢出。四个旧路径 `artifacts`、`templates`、`files`、`processing` 均显示页面不存在。保留页面未请求记忆管理接口。

成员用例首次错误地把工作区路径加在个人地址前，修正为菜单实际使用的全局路径后通过。Next.js 16.4.1 开发服务首次提示依赖升级并中止，重新启动后完成验证。未调整框架版本。
