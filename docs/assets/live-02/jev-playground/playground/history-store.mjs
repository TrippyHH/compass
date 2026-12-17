import { mkdir, readFile, open, chmod } from 'node:fs/promises';
import { dirname } from 'node:path';
import { historyRecord } from './history-data.mjs';
export function historyStore(path) {
  let queue = Promise.resolve();
  async function read() {
    let source;
    try { source = await readFile(path, 'utf8'); } catch (error) { if (error.code === 'ENOENT') return []; throw error; }
    return [...new Map(source.split('\n').filter(Boolean).map(line => { const value = historyRecord(JSON.parse(line)); return [value.id, value]; })).values()];
  }
  return {
    path,
    read: async () => { await queue; return read(); },
    append(value) {
      const record = historyRecord(value);
      const task = queue.then(async () => {
        const records = await read();
        if (records.some(item => item.id === record.id)) return;
        await mkdir(dirname(path), { recursive: true, mode: 0o700 });
        await chmod(dirname(path), 0o700);
        const file = await open(path, 'a', 0o600);
        try { await file.writeFile(JSON.stringify(record) + '\n'); await file.sync(); } finally { await file.close(); }
        await chmod(path, 0o600);
      });
      queue = task.catch(() => {});
      return task;
    },
  };
}
