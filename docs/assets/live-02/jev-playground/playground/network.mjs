import { lookup as systemLookup } from 'node:dns';
import { Resolver } from 'node:dns/promises';
import { Agent } from 'undici';

const providers = new Set(['api.typesafe.ai', 'api.deepseek.com']);

// Query the configured DNS servers directly: macOS getaddrinfo can stall behind
// a tunnel resolver. Keep normal TLS hostname validation and dual-stack dialing.
export function providerLookup({ makeResolver = () => new Resolver({ timeout: 2000, tries: 1 }), fallback = systemLookup } = {}) {
  return (hostname, options, callback) => {
    if (!providers.has(hostname)) return fallback(hostname, options, callback);
    const family = typeof options === 'number' ? options : options?.family;
    const resolver = makeResolver();
    const families = family === 4 || family === 6 ? [family] : [4, 6];
    Promise.allSettled(families.map(async family => {
      const ips = await (family === 4 ? resolver.resolve4(hostname) : resolver.resolve6(hostname));
      return ips.map(address => ({ address, family }));
    })).then(results => {
      const addresses = results.flatMap(r => r.status === 'fulfilled' ? r.value : []);
      if (!addresses.length) {
        // Retain OS-specific resolution as a fallback when direct DNS is unavailable.
        return fallback(hostname, options, callback);
      }
      if (options?.all) callback(null, addresses);
      else callback(null, addresses[0].address, addresses[0].family);
    }).catch(callback);
  };
}

export function providerTransport() {
  const dispatcher = new Agent({ connect: { lookup: providerLookup(), timeout: 10000 } });
  return {
    fetch: (url, options) => fetch(url, { ...options, dispatcher }),
    close: () => dispatcher.close(),
  };
}

export function relayFailure(error, provider, aborted) {
  const name = provider === 'jev' ? 'JEV' : 'DeepSeek';
  const code = error?.cause?.code ?? error?.code;
  if (aborted || code === 'UND_ERR_CONNECT_TIMEOUT' || code === 'ETIMEDOUT') {
    return { status: 504, code: 'UPSTREAM_TIMEOUT', error: `${name} 连接超时，请检查网络后重试。` };
  }
  if (['ENOTFOUND', 'EAI_AGAIN', 'ENODATA'].includes(code)) {
    return { status: 502, code: 'UPSTREAM_DNS_FAILED', error: `${name} 域名解析失败，请检查本机 DNS 后重试。` };
  }
  return { status: 502, code: 'UPSTREAM_UNAVAILABLE', error: `${name} 暂时无法连接，请稍后重试。` };
}
