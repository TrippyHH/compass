import { mkdir, readFile, writeFile, rename, chmod, unlink } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { homedir } from 'node:os';
import { randomUUID } from 'node:crypto';

export const defaultCredentialsPath = join(homedir(), '.config', 'geektime-course', 'jev-playground', 'credentials.json');
export function credentialStore(path = defaultCredentialsPath) {
  let pending = Promise.resolve();
  async function read() {
    try {
      const value = JSON.parse(await readFile(path, 'utf8'));
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid configuration');
      for (const provider of ['jev', 'deepseek']) if (value[provider] !== undefined && (typeof value[provider] !== 'string' || !/^\S{1,4096}$/.test(value[provider]))) throw new Error('Invalid credential');
      return { jev: value.jev, deepseek: value.deepseek };
    } catch (error) { if (error.code === 'ENOENT') return {}; throw new Error('无法读取密钥配置文件，请检查文件格式与权限。'); }
  }
  function mutate(operation) {
    const result = pending.then(operation);
    pending = result.catch(() => {});
    return result;
  }
  return {
    path,
    read: async () => { await pending; return read(); },
    save: patch => mutate(async () => {
      if (!patch || typeof patch !== 'object' || Array.isArray(patch) || Object.keys(patch).some(k => !['jev', 'deepseek'].includes(k))) throw new Error('密钥配置字段无效。');
      for (const value of Object.values(patch)) if (typeof value !== 'string' || !/^\S{1,4096}$/.test(value)) throw new Error('密钥不能为空、包含空白或超过长度限制。');
      const value = { ...await read(), ...patch };
      await mkdir(dirname(path), { recursive: true, mode: 0o700 });
      await chmod(dirname(path), 0o700);
      const temp = `${path}.${randomUUID()}.tmp`;
      try {
        await writeFile(temp, JSON.stringify(value, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
        await rename(temp, path); await chmod(path, 0o600);
      } finally { await unlink(temp).catch(() => {}); }
    }),
    clear: () => mutate(async () => { await unlink(path).catch(error => { if (error.code !== 'ENOENT') throw error; }); }),
  };
}
