/** Offline publication by an operator with write access to the Web document root. */
import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, link, rename, unlink, writeFile } from "node:fs/promises";
import { dirname, join, isAbsolute } from "node:path";
import { binding, collection } from "../src/server/modules/documents/contracts.ts";

const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");

async function publish() {
  const [input, expected = "empty"] = process.argv.slice(2);
  const root = process.env.COMPASS_DOCUMENTS_ROOT;
  if (!root || !isAbsolute(root) || !input || !/^(?:empty|[a-f0-9]{64})$/.test(expected))
    throw Error(
      "Use an absolute COMPASS_DOCUMENTS_ROOT and pass package.json [previous binding SHA-256].",
    );
  const { grants, knownAt, ...source } = JSON.parse(await readFile(input, "utf8"));
  const data = collection.parse(source);
  for (const doc of data.documents) {
    for (const section of doc.sections) section.text = section.text.normalize("NFC");
  }
  const content = Buffer.from(JSON.stringify(data));
  const collectionDigest = digest(content);
  const policy = binding.parse({ grants, knownAt, collectionDigest });
  const ids = new Set(data.documents.map((doc) => doc.docId));
  if (policy.grants.some((row) => row.docIds.some((id) => !ids.has(id))))
    throw Error("Unknown grant target");
  const manifest = Buffer.from(JSON.stringify(policy));
  if (content.length > 32 * 1024 * 1024 || manifest.length > 1048576)
    throw Error("Package too large");
  const file = join(root, "collections", collectionDigest + ".json");
  const target = join(root, "bindings", data.tenantId, data.workspaceId + ".json");
  await mkdir(dirname(file), { recursive: true, mode: 0o700 });
  await mkdir(dirname(target), { recursive: true, mode: 0o700 });
  const lock = target + ".lock";
  await writeFile(lock, "", { flag: "wx", mode: 0o600 });
  try {
    const previous = await readFile(target).catch((error) => {
      if (error.code === "ENOENT") return null;
      throw error;
    });
    if ((previous ? digest(previous) : "empty") !== expected)
      throw Error("Workspace binding changed. Verify its digest before replacing it.");
    const temp = file + "." + randomUUID();
    await writeFile(temp, content, { flag: "wx", mode: 0o600 });
    try {
      await link(temp, file);
    } catch (error) {
      if (error.code !== "EEXIST" || digest(await readFile(file)) !== collectionDigest) throw error;
    } finally {
      await unlink(temp);
    }
    await writeFile(lock, manifest, { mode: 0o600 });
    await rename(lock, target);
    console.log(
      JSON.stringify({
        collectionDigest,
        bindingDigest: digest(manifest),
        documents: data.documents.length,
      }),
    );
  } catch (error) {
    await unlink(lock);
    throw error;
  }
}

await publish();
