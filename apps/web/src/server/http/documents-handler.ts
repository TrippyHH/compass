import "server-only";
import { timingSafeEqual } from "node:crypto";
import { z } from "zod";
import { authorizeRuntime } from "../composition";
import {
  DocumentDenied,
  envelope,
  executeDocuments,
  parseOperation,
} from "../modules/documents/public";
import { ApplicationError } from "../platform/errors";
import { readJson } from "./responses";

export async function documentsHandler(request: Request, op: string) {
  const token = process.env.COMPASS_AGENT_SERVICE_TOKEN;
  const supplied = Buffer.from(request.headers.get("authorization") ?? "");
  const expected = Buffer.from("Bearer " + token);
  const headers = { "Cache-Control": "private, no-store" };
  const denied = () => Response.json({ code: "access_denied" }, { status: 403, headers });
  if (!token || supplied.length !== expected.length || !timingSafeEqual(supplied, expected))
    return denied();
  try {
    const { args, ...principal } = envelope.parse(await readJson(request, 65536));
    const operation = parseOperation(op, args);
    const access = await authorizeRuntime(
      {
        actor_user_id: principal.actor_user_id,
        purpose: "chat",
        scope: {
          kind: "tenant",
          tenant_id: principal.tenant_id,
          workspace_id: principal.workspace_id,
        },
      },
      false,
    );
    if (!access.runFacts) return denied();
    const result = await executeDocuments(principal, operation, access.runFacts.timezone).catch(
      (error) => {
        if (error instanceof DocumentDenied) throw error;
        throw new ApplicationError("unavailable", "资料服务暂不可用。");
      },
    );
    return Response.json(result, { headers });
  } catch (error) {
    if (
      error instanceof DocumentDenied ||
      (error instanceof ApplicationError &&
        ["forbidden", "not_found", "unauthenticated"].includes(error.code))
    )
      return denied();
    const invalid =
      error instanceof z.ZodError ||
      (error instanceof ApplicationError && error.code === "validation_failed");
    return Response.json(
      { code: invalid ? "invalid_parameters" : "document_service_unavailable" },
      {
        status: invalid ? 422 : 503,
        headers,
      },
    );
  }
}
