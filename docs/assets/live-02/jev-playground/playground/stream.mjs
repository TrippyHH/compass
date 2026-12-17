// Parse real SSE frames; preserve both the wire text and unmodified model deltas.
export async function readDeepseekStream(response, state, onUpdate = () => {}) {
  if (!response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('DeepSeek 未返回 SSE 流，请检查服务是否支持 stream。');
  if (!response.body) throw new Error('DeepSeek 响应缺少可读取的数据流。');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '', data = [], bytes = 0;
  function dispatch() {
    if (!data.length) return;
    const payload = data.join('\n'); data = [];
    if (payload === '[DONE]') { state.done = true; onUpdate(state); return; }
    let event;
    try { event = JSON.parse(payload); } catch { throw new Error('DeepSeek SSE 事件包含无效 JSON。'); }
    state.events.push(event);
    if (event.error) throw new Error('DeepSeek 流中返回错误，已保留收到的事件。');
    if (event.model) state.model = event.model;
    if (event.usage) state.usage = event.usage;
    for (const choice of event.choices ?? []) {
      if (choice.index !== 0) continue;
      if (typeof choice.delta?.content === 'string') state.content += choice.delta.content;
      if (typeof choice.delta?.reasoning_content === 'string') state.reasoning += choice.delta.reasoning_content;
      if (choice.finish_reason) state.finishReason = choice.finish_reason;
    }
    onUpdate(state);
  }
  function line(value) {
    if (value.endsWith('\r')) value = value.slice(0, -1);
    if (!value) dispatch();
    else if (value.startsWith('data:')) data.push(value.slice(5).replace(/^ /, ''));
  }
  function consume(text) {
    pending += text;
    let end;
    while ((end = pending.indexOf('\n')) >= 0 && !state.done) {
      const value = pending.slice(0, end); pending = pending.slice(end + 1); line(value);
    }
  }
  try {
    while (!state.done) {
      const { value, done } = await reader.read();
      if (done) { consume(decoder.decode()); if (pending) line(pending); dispatch(); break; }
      bytes += value.byteLength;
      if (bytes > 2 * 1024 * 1024) throw new Error('响应流超过本 Demo 的 2 MiB 限制。');
      const text = decoder.decode(value, { stream: true });
      state.wire += text;
      onUpdate(state); // First network bytes are distinct from first model content.
      consume(text);
    }
    if (!state.done) throw new Error('DeepSeek 流意外结束：缺少 [DONE]，保留已收到的内容。');
    return state;
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
}
