// Fallback names verified against official documentation on 2026-10-28.
// GET /models is the authority once credentials are available; no model whitelist.
export const deepseekModelsEndpoint = 'https://api.deepseek.com/models';
export const documentedModels = Object.freeze([
  { id: 'deepseek-flash', name: 'DeepSeek Flash' },
  { id: 'deepseek-v4-pro', name: 'DeepSeek V4 Pro' },
  { id: 'deepseek-v4-flash', name: '兼容名称 → Flash' },
  { id: 'deepseek-v4-flash-vision-exp', name: '兼容名称 → Flash' },
]);
export function parseModels(payload) {
  if (!Array.isArray(payload?.data)) throw new Error('模型列表格式无效。');
  const unique = new Map();
  for (const model of payload.data) {
    if (typeof model?.id !== 'string' || !model.id.trim()) throw new Error('模型列表缺少有效 ID。');
    unique.set(model.id, { id: model.id, name: typeof model.name === 'string' ? model.name : model.id });
  }
  return [...unique.values()];
}
export async function loadDeepseekModels({ proxy = false, key, signal, fetchImpl = fetch } = {}) {
  if (!proxy && !key?.trim()) throw new Error('请先填写 DeepSeek 密钥，再刷新列表。');
  const response = await fetchImpl(proxy ? '../api/deepseek/models' : deepseekModelsEndpoint, {
    method: proxy ? 'POST' : 'GET',
    headers: { ...(proxy ? { 'Content-Type': 'application/json' } : {}), ...(key?.trim() ? { Authorization: `Bearer ${key.trim()}` } : {}) },
    ...(proxy ? { body: '{}' } : {}),
    signal, credentials: 'omit', redirect: 'error', cache: 'no-store',
  });
  if (!response.ok) throw new Error(response.status === 401 ? 'DeepSeek 密钥无效或尚未设置，请更新后重试。' : `模型列表获取失败（HTTP ${response.status}），请稍后刷新。`);
  return parseModels(await response.json());
}
