export function historyRecord(value) {
  const text = (key, max = 256) => { if (typeof value[key] !== 'string' || !value[key] || value[key].length > max) throw new Error(`Invalid ${key}`); return value[key]; };
  const number = key => { if (!Number.isFinite(value[key]) || value[key] < 0) throw new Error(`Invalid ${key}`); return value[key]; };
  if (!value || !['jev', 'deepseek'].includes(value.provider) || typeof value.ok !== 'boolean' || ![true, false, null].includes(value.pass) || typeof value.warmup !== 'boolean' || typeof value.cancelled !== 'boolean' || !Number.isInteger(value.round)) throw new Error('Invalid history record');
  if (!/^[a-f0-9]{64}$/.test(value.caseHash)) throw new Error('Invalid case hash');
  // Allowlist metrics only. No credentials, prompts, customer text, or response bodies.
  return { id: text('id'), runId: text('runId'), createdAt: text('createdAt', 40), provider: value.provider, model: text('model'), requestedModel: text('requestedModel'), caseHash: value.caseHash, round: value.round, warmup: value.warmup, ok: value.ok, pass: value.pass, cancelled: value.cancelled, ms: number('ms') };
}
export function aggregateHistory(records, caseHash = '') {
  const groups = new Map();
  for (const r of records) {
    if (caseHash && r.caseHash !== caseHash) continue;
    const key = JSON.stringify([r.provider, r.requestedModel]);
    if (!groups.has(key)) groups.set(key, { provider: r.provider, model: r.requestedModel, responseModels: [], attempts: 0, valid: 0, failed: 0, cancelled: 0, warmup: 0, graded: 0, correct: 0, timings: [] });
    const group = groups.get(key);
    if (!group.responseModels.includes(r.model)) group.responseModels.push(r.model);
    if (r.warmup) { group.warmup++; continue; }
    if (r.cancelled) { group.cancelled++; continue; }
    group.attempts++;
    if (r.ok) { group.valid++; group.timings.push(r.ms); } else group.failed++;
    if (r.pass !== null) { group.graded++; if (r.ok && r.pass) group.correct++; }
  }
  return [...groups.values()].map(g => {
    const sorted = g.timings.sort((a, b) => a - b), quantile = p => sorted.length ? sorted[Math.ceil(sorted.length * p) - 1] : null;
    const { timings, ...rest } = g;
    return { ...rest, p50: quantile(.5), p95: quantile(.95), accuracy: g.graded ? g.correct / g.graded * 100 : null };
  }).sort((a,b) => (a.provider === b.provider ? 0 : a.provider === 'jev' ? -1 : 1) || a.model.localeCompare(b.model));
}
