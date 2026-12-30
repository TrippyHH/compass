import {
  createHmac,
  createCipheriv,
  createDecipheriv,
  randomBytes,
  timingSafeEqual,
  hkdfSync,
} from "node:crypto";
import { lookup } from "node:dns";
import { isIP } from "node:net";
import ipaddr from "ipaddr.js";
import { Agent } from "undici";
import { principal, requireThat, type Principal } from "./policy.ts";
const env = process.env;
export const port = Number(env.MCP_GATEWAY_PORT || env.PORT || 8105);
export const origin = env.MCP_GATEWAY_PUBLIC_URL || "http://127.0.0.1:" + port;
export const audience = "compass-mcp-gateway:/mcp";
const secret = env.MCP_GATEWAY_SERVICE_SECRET || "";
const raw = env.MCP_GATEWAY_ENCRYPTION_KEY || "";
const key = Buffer.from(raw, /^[0-9a-f]{64}$/i.test(raw) ? "hex" : "base64");
export const ready =
  secret.length >= 32 && key.length === 32 && Boolean(env.MCP_GATEWAY_DATABASE_URL);
function mac(text: string, aud: string) {
  const signing =
    aud === audience
      ? secret
      : Buffer.from(hkdfSync("sha256", secret, aud, "compass-upstream-assertion", 32));
  return createHmac("sha256", signing).update(text).digest();
}
export function sign(p: Principal, aud: string) {
  const body = Buffer.from(
    JSON.stringify({ ...p, aud, exp: Math.floor(Date.now() / 1000) + 60 }),
  ).toString("base64url");
  return body + "." + mac(body, aud).toString("base64url");
}
export function verify(value: string, aud = audience) {
  const [body, sig, extra] = value.split(".");
  requireThat(ready && body && sig && extra === undefined, "unauthorized", 401);
  const actual = Buffer.from(sig, "base64url");
  requireThat(actual.length === 32 && timingSafeEqual(actual, mac(body, aud)), "unauthorized", 401);
  const data = JSON.parse(Buffer.from(body, "base64url").toString("utf8"));
  const now = Date.now() / 1000;
  requireThat(
    data.aud === aud && Number.isInteger(data.exp) && data.exp > now && data.exp <= now + 300,
    "unauthorized",
    401,
  );
  return principal.parse(data);
}
// 绑定服务与租户，避免将一个服务的密文复制给另一个服务使用。
export function seal(input: string, identity: string) {
  const iv = randomBytes(12),
    cipher = createCipheriv("aes-256-gcm", key, iv);
  cipher.setAAD(Buffer.from(identity));
  const bytes = Buffer.concat([cipher.update(input), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), bytes]).toString("base64");
}
export function unseal(input: string, identity: string) {
  const b = Buffer.from(input, "base64"),
    dec = createDecipheriv("aes-256-gcm", key, b.subarray(0, 12));
  dec.setAAD(Buffer.from(identity));
  dec.setAuthTag(b.subarray(12, 28));
  return Buffer.concat([dec.update(b.subarray(28)), dec.final()]).toString();
}
function permittedAddress(ip: string, local: boolean) {
  const range = ipaddr.process(ip).range();
  return range === "unicast" || (local && range === "loopback");
}
function listed(k: string, origin: string) {
  return (env[k] || "")
    .split(",")
    .map((s) => s.trim())
    .includes(origin);
}
export function endpointPolicy(value: string) {
  const u = new URL(value),
    local = listed("MCP_GATEWAY_LOCAL_ORIGINS", u.origin);
  const host = u.hostname.replace(/^\[|\]$/g, "");
  requireThat(
    !u.username &&
      !u.password &&
      !u.hash &&
      !u.search &&
      ((u.protocol === "https:" && listed("MCP_GATEWAY_ALLOWED_ORIGINS", u.origin)) ||
        (local && ["http:", "https:"].includes(u.protocol))),
    "endpoint_denied",
    422,
  );
  if (isIP(host)) requireThat(permittedAddress(host, local), "endpoint_denied", 422);
  return u;
}
// 检查连接实际使用的每个地址，不在校验后再发起一次独立 DNS 解析。
export function dispatcher(url: URL) {
  const local = listed("MCP_GATEWAY_LOCAL_ORIGINS", url.origin);
  return new Agent({
    connect: {
      lookup(host, options, done) {
        lookup(host, { ...options, all: true }, (err, rows) => {
          if (err || !rows.length || !rows.every((r) => permittedAddress(r.address, local)))
            return done(err || new Error("endpoint_denied"), "", 4);
          if (options.all) done(null, rows);
          else done(null, rows[0].address, rows[0].family);
        });
      },
    },
  });
}
