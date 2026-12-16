import { randomUUID } from "node:crypto";
import { link, mkdir, open, unlink, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { binding, collection, pinSchema, type Principal, type Pin } from "./contracts";
import { sha256 } from "./search";

function missing(error: unknown) {
  return (error as NodeJS.ErrnoException)?.code === "ENOENT";
}

async function read(file: string, limit: number) {
  const handle = await open(file, "r");
  try {
    const stat = await handle.stat();
    if (!stat.isFile() || stat.size > limit) throw Error("Invalid document store object");
    return await handle.readFile();
  } finally {
    await handle.close();
  }
}

async function optional(file: string) {
  try {
    return JSON.parse((await read(file, 1048576)).toString("utf8"));
  } catch (error) {
    if (missing(error)) return undefined;
    throw error;
  }
}

export class DocumentStore {
  constructor(
    private readonly root: string,
    private readonly pins: string,
  ) {
    if (!isAbsolute(root) || !isAbsolute(pins) || resolve(root) === resolve(pins))
      throw Error("Invalid document storage directories");
  }

  private path(p: Principal) {
    return join(this.pins, p.tenant_id, p.workspace_id, p.run_id + ".json");
  }

  private async policy(p: Principal) {
    const raw = await optional(join(this.root, "bindings", p.tenant_id, p.workspace_id + ".json"));
    return raw === undefined ? null : binding.parse(raw);
  }

  private async documents(p: Principal, digest: string) {
    const bytes = await read(join(this.root, "collections", digest + ".json"), 32 * 1024 * 1024);
    if (sha256(bytes) !== digest) throw Error("Document digest mismatch");
    const data = collection.parse(
      JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)),
    );
    if (data.tenantId !== p.tenant_id || data.workspaceId !== p.workspace_id)
      throw Error("Document owner mismatch");
    return data.documents;
  }

  private async load(p: Principal) {
    const raw = await optional(this.path(p));
    if (raw === undefined) return null;
    const pin = pinSchema.parse(raw);
    if (
      pin.actor_user_id !== p.actor_user_id ||
      pin.tenant_id !== p.tenant_id ||
      pin.workspace_id !== p.workspace_id ||
      pin.run_id !== p.run_id
    )
      throw new DocumentDenied();
    return pin;
  }

  async pin(p: Principal, timeZone: string, acceptedAt?: string): Promise<Pin> {
    const existing = await this.load(p);
    if (existing) return existing;
    const current = await this.policy(p);
    const now = Math.min(Date.now(), acceptedAt ? Date.parse(acceptedAt) : Infinity);
    const knownAt = new Date(Math.min(now, current?.knownAt ? Date.parse(current.knownAt) : now));
    const docIds = current?.grants.find((g) => g.actorId === p.actor_user_id)?.docIds ?? [];
    const candidate: Pin = {
      ...p,
      knownAt: knownAt.toISOString(),
      day: new Intl.DateTimeFormat("sv-SE", { timeZone }).format(knownAt),
      collectionDigest: current?.collectionDigest ?? null,
      docIds,
    };
    if (current) await this.documents(p, current.collectionDigest);
    const file = this.path(p);
    await mkdir(dirname(file), { recursive: true, mode: 0o700 });
    const tmp = file + "." + randomUUID();
    await writeFile(tmp, JSON.stringify(candidate), { flag: "wx", mode: 0o600 });
    try {
      await link(tmp, file);
      return candidate;
    } catch (error) {
      if ((error as NodeJS.ErrnoException)?.code !== "EEXIST") throw error;
      const winner = await this.load(p);
      if (!winner) throw Error("Missing winning pin");
      return winner;
    } finally {
      await unlink(tmp);
    }
  }

  async view(p: Principal) {
    const pin = await this.load(p);
    if (!pin) throw new DocumentDenied();
    if (!pin.collectionDigest) return { pin, docs: [] };
    const current = await this.policy(p);
    if (!current) return { pin, docs: [] };
    const grants = new Set(current.grants.find((g) => g.actorId === p.actor_user_id)?.docIds);
    const docs = await this.documents(p, pin.collectionDigest);
    const visible = docs.filter(
      (d) =>
        pin.docIds.includes(d.docId) &&
        grants.has(d.docId) &&
        Date.parse(d.publishedAt) <=
          Math.min(
            Date.parse(pin.knownAt),
            current.knownAt ? Date.parse(current.knownAt) : Infinity,
          ),
    );
    if (current.collectionDigest === pin.collectionDigest) return { pin, docs: visible };
    // A replacement may revoke an old version or change its contents, never add to this Run.
    const live = await this.documents(p, current.collectionDigest);
    const retained = new Set(live.map((d) => sha256(JSON.stringify(d))));
    return { pin, docs: visible.filter((d) => retained.has(sha256(JSON.stringify(d)))) };
  }
}
export class DocumentDenied extends Error {}
