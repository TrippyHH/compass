import "server-only";
import { z } from "zod";
import { envelope, readArgs, searchArgs, verifyArgs, type Principal } from "./contracts";
import { locate, rank, sha256 } from "./search";
import { DocumentDenied, DocumentStore } from "./store";

export { DocumentDenied, envelope };

export function parseOperation(op: string, args: unknown) {
  switch (op) {
    case "pin":
      return {
        op,
        args: z
          .strictObject({ acceptedAt: z.iso.datetime({ offset: true }).optional() })
          .parse(args),
      } as const;
    case "search":
      return { op, args: searchArgs.parse(args) } as const;
    case "read":
      return { op, args: readArgs.parse(args) } as const;
    case "verify":
      return { op, args: verifyArgs.parse(args) } as const;
    default:
      throw new DocumentDenied();
  }
}

export async function executeDocuments(
  p: Principal,
  request: ReturnType<typeof parseOperation>,
  timeZone: string,
) {
  const root = process.env.COMPASS_DOCUMENTS_ROOT;
  const pins = process.env.COMPASS_DOCUMENTS_PIN_DIR;
  if (!root && !pins && request.op === "pin")
    return { status: "empty", reason: "no_library", collectionDigest: null };
  if (!root || !pins) throw Error("Document storage not configured");
  const store = new DocumentStore(root, pins);
  if (request.op === "pin") await store.pin(p, timeZone, request.args.acceptedAt);
  const { pin, docs } = await store.view(p);
  const meta = { knownAt: pin.knownAt, collectionDigest: pin.collectionDigest };
  const empty = pin.collectionDigest ? "no_indexed_documents" : "no_library";
  if (request.op === "pin")
    return docs.length ? { ...meta, status: "ok" } : { ...meta, status: "empty", reason: empty };
  if (request.op === "search") {
    const sections = rank(docs, request.args, pin.day).map(({ doc, section }) => ({
      ...locate(pin, doc, section),
      summary: Array.from(section.text).slice(0, 180).join(""),
    }));
    return {
      ...meta,
      retrievalMode: "lexical",
      sections,
      ...(sections.length
        ? { status: "ok" }
        : { status: "empty", reason: docs.length ? "no_match" : empty }),
    };
  }
  const needed = new Set(request.op === "read" ? [request.args.sourceRef] : request.args.refs);
  for (const doc of docs) {
    for (const [index, section] of doc.sections.entries()) {
      const ref = locate(pin, doc, section).sourceRef;
      if (!needed.delete(ref)) continue;
      if (request.op === "read") {
        const target = doc.sections[index + request.args.offset];
        if (!target) return { ...meta, status: "empty", reason: "no_match", sections: [] };
        return {
          ...meta,
          status: "ok",
          sections: [{ ...locate(pin, doc, target), text: target.text }],
        };
      }
    }
    if (!needed.size) break;
  }
  if (request.op === "read") throw new DocumentDenied();
  const allowed = needed.size === 0;
  return {
    allowed,
    accessDigest: sha256(JSON.stringify([pin.run_id, request.args.refs, allowed])),
  };
}
