import assert from "node:assert/strict";
import { test } from "node:test";
import { Client } from "pg";

const enabled = process.env.MCP_GATEWAY_ACCEPTANCE === "true";

test(
  "AC-07/08 运行账号可读、可追加，数据库拒绝改写、删除和清空历史",
  { skip: !enabled },
  async (t) => {
    const url = new URL(process.env.MCP_GATEWAY_DATABASE_URL ?? "");
    assert.equal(url.hostname, "127.0.0.1");
    assert.match(url.pathname, /^\/\w+_test_\w+$/);
    const db = new Client({ connectionString: url.href });
    await db.connect();
    t.after(() => db.end());
    const {
      rows: [identity],
    } = await db.query("SELECT current_database() AS db, current_user AS role");
    assert.equal(identity.db, url.pathname.slice(1));
    assert.equal(identity.role, url.username);
    for (const table of ["gateway.tool_audit_log", "gateway.versions"]) {
      const {
        rows: [grants],
      } = await db.query(
        `SELECT has_table_privilege($1, 'SELECT') AS readable,
              has_table_privilege($1, 'INSERT') AS appendable`,
        [table],
      );
      assert.deepEqual(grants, { readable: true, appendable: true });
      // 即使权限配置意外放宽，空谓词与事务回滚也会保留测试库历史。
      for (const statement of [
        `UPDATE ${table} SET ${table === "gateway.versions" ? "reason = reason" : "decision = decision"} WHERE false`,
        `DELETE FROM ${table} WHERE false`,
        `TRUNCATE ${table}`,
      ]) {
        await db.query("BEGIN");
        try {
          await db.query("SET LOCAL lock_timeout = '1s'");
          await assert.rejects(db.query(statement), { code: "42501" }, statement);
        } finally {
          await db.query("ROLLBACK");
        }
      }
    }
  },
);
