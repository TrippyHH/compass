import { createHash } from "node:crypto";
import type { Document, Pin, Search, Section } from "./contracts";

export function sha256(value: string | Buffer) {
  return createHash("sha256").update(value).digest("hex");
}

export function locate(pin: Pin, doc: Document, section: Section) {
  const sectionHash = sha256(section.text);
  const sourceRef = sha256(
    JSON.stringify([
      pin.tenant_id,
      pin.workspace_id,
      pin.actor_user_id,
      pin.run_id,
      pin.collectionDigest,
      doc.docId,
      doc.version,
      section.sectionId,
      sectionHash,
    ]),
  );
  return {
    docId: doc.docId,
    version: doc.version,
    kind: doc.kind,
    title: doc.title,
    issuer: doc.issuer,
    entities: doc.entities,
    publishedAt: doc.publishedAt,
    effectiveFrom: doc.effectiveFrom,
    effectiveTo: doc.effectiveTo,
    sectionId: section.sectionId,
    heading: section.heading,
    sectionHash,
    sourceRef,
  };
}

function normalize(value: string) {
  return value.normalize("NFKC").toLowerCase();
}

// Preserve whole identifiers. In Han text keep overlapping character pairs.
function terms(value: string): string[] {
  const tokens = normalize(value).match(/\p{Script=Han}+|[a-z0-9]+(?:[._-][a-z0-9]+)*/gu) ?? [];
  return tokens.flatMap((token) => {
    const chars = Array.from(token);
    return /^\p{Script=Han}/u.test(token) && chars.length > 1
      ? chars.slice(1).map((ch, i) => chars[i] + ch)
      : [token];
  });
}

export function rank(docs: Document[], query: Search, day: string) {
  const date = query.businessDate ?? day;
  if (date > day) return [];
  const rows = docs
    .filter(
      (d) =>
        (!query.kind || query.kind === d.kind) &&
        (!query.entity ||
          d.entities.some((entity) => normalize(entity) === normalize(query.entity!))) &&
        d.effectiveFrom <= date &&
        (query.historical && !query.businessDate
          ? !!d.effectiveTo && d.effectiveTo <= day
          : !d.effectiveTo || date < d.effectiveTo),
    )
    .flatMap((doc) => doc.sections.map((section) => ({ doc, section, score: 0 })));
  const wanted = new Set(terms(query.query));
  if (!rows.length || !wanted.size) return [];
  const fields: [number, (d: Document, s: Section) => string][] = [
    [6, (d) => d.docId],
    [3, (d, s) => d.title + " " + s.heading],
    [2, (d) => d.aliases.join(" ")],
    [1, (_, s) => s.text],
  ];
  // Corpus statistics must be computed after access, version and business filters.
  for (const [weight, field] of fields) {
    const df = new Map<string, number>();
    let total = 0;
    const records = rows.map(({ doc, section }) => {
      const tokens = terms(field(doc, section));
      const tf = new Map<string, number>();
      for (const token of tokens) {
        if (wanted.has(token)) tf.set(token, (tf.get(token) ?? 0) + 1);
      }
      for (const token of tf.keys()) df.set(token, (df.get(token) ?? 0) + 1);
      total += tokens.length;
      return { tf, length: tokens.length };
    });
    if (!total) continue;
    records.forEach(({ tf, length }, i) => {
      const norm = 1.2 * (0.25 + (0.75 * length * rows.length) / total);
      for (const [term, count] of tf) {
        const idf = Math.log((rows.length + 1) / (df.get(term)! + 0.5));
        rows[i].score += (weight * idf * count * 2.2) / (count + norm);
      }
    });
  }
  const exact = (doc: Document) => Number(wanted.has(normalize(doc.docId)));
  const ranked = rows
    .filter((row) => row.score > 0)
    .sort((a, b) => {
      const delta = exact(b.doc) - exact(a.doc) || b.score - a.score;
      if (delta) return delta;
      const left = [a.doc.docId, a.doc.version, a.section.sectionId];
      const right = [b.doc.docId, b.doc.version, b.section.sectionId];
      for (let i = 0; i < left.length; i++) {
        if (left[i] !== right[i]) return left[i] < right[i] ? -1 : 1;
      }
      return 0;
    })
    .slice(0, 10);
  // If multiple versions of the leading clause apply, keep the conflicting versions together.
  const first = ranked[0];
  if (!first) return [];
  const same = (r: typeof first) =>
    r.doc.docId === first.doc.docId && r.section.sectionId === first.section.sectionId;
  return [...ranked.filter(same), ...ranked.filter((r) => !same(r))].slice(0, 3);
}
