import { z } from "zod";

const id = z.uuid().toLowerCase();
const label = z.string().trim().min(1).max(160);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const instant = z.iso.datetime({ offset: true });
const kind = z.enum(["knowledge", "history", "external"]);

export const principal = z.strictObject({
  actor_user_id: id,
  tenant_id: id,
  workspace_id: id,
  run_id: id,
});
export const envelope = principal.extend({ args: z.record(z.string(), z.unknown()) });
export type Principal = z.infer<typeof principal>;

const section = z.strictObject({
  sectionId: label,
  heading: label,
  text: z
    .string()
    .min(1)
    .max(4000)
    .refine((s) => s.trim().length > 0),
});
const document = z
  .strictObject({
    docId: label,
    version: label,
    kind,
    title: label,
    issuer: label,
    aliases: z.array(label).max(64).default([]),
    entities: z.array(label).max(64).default([]),
    publishedAt: instant,
    effectiveFrom: z.iso.date(),
    effectiveTo: z.iso.date().optional(),
    sections: z.array(section).min(1).max(256),
  })
  .refine((d) => !d.effectiveTo || d.effectiveTo > d.effectiveFrom)
  .refine((d) => new Set(d.sections.map((s) => s.sectionId)).size === d.sections.length);
export type Document = z.infer<typeof document>;
export type Section = z.infer<typeof section>;

export const collection = z.strictObject({
  tenantId: id,
  workspaceId: id,
  documents: z
    .array(document)
    .max(512)
    .refine(
      (docs) => new Set(docs.map((d) => JSON.stringify([d.docId, d.version]))).size === docs.length,
    ),
});
export const binding = z.strictObject({
  collectionDigest: digest,
  knownAt: instant.optional(),
  grants: z
    .array(z.strictObject({ actorId: id, docIds: z.array(label).max(512) }))
    .refine((rows) => new Set(rows.map((row) => row.actorId)).size === rows.length),
});
export const pinSchema = principal.extend({
  knownAt: instant,
  day: z.iso.date(),
  collectionDigest: digest.nullable(),
  docIds: z.array(label).max(512),
});
export type Pin = z.infer<typeof pinSchema>;
export const searchArgs = z.strictObject({
  query: z.string().trim().min(1).max(256),
  kind: kind.optional(),
  entity: label.optional(),
  businessDate: z.iso.date().optional(),
  historical: z.boolean().default(false),
});
export type Search = z.infer<typeof searchArgs>;
export const readArgs = z.strictObject({
  sourceRef: digest,
  offset: z.number().int().min(-1).max(1).default(0),
});
export const verifyArgs = z.strictObject({ refs: z.array(digest).min(1).max(64) });
