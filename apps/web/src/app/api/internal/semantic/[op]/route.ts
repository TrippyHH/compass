import { timingSafeEqual } from "node:crypto";
import { z } from "zod";
import { uuid } from "@/contracts/web";
import { ApplicationError } from "@/server/platform/errors";
import { readJson } from "@/server/http/responses";
import { executeInternalSemanticOp } from "@/server/semantic-internal";

export const runtime = "nodejs";

const envelopeSchema = z.strictObject({
  context: z.strictObject({
    actor_user_id: uuid,
    scope: z.strictObject({
      kind: z.literal("tenant"),
      tenant_id: uuid,
      workspace_id: uuid,
    }),
  }),
  payload: z.record(z.string(), z.unknown()).default({}),
});

/**
 * 服务间内部语义协议入口：POST /api/internal/semantic/[op]
 * 仅接受携带 COMPASS_AGENT_SERVICE_TOKEN 的可信 Agent 调用，经组合边界鉴权并回传 no-store。
 */
export async function POST(
  request: Request,
  routeContext: { params: Promise<{ op: string }> },
) {
  const expected = process.env.COMPASS_AGENT_SERVICE_TOKEN;
  const actual = request.headers.get("authorization") ?? "";
  const bearer = `Bearer ${expected}`;
  const headers = { "Cache-Control": "no-store" };
  if (
    !expected ||
    Buffer.byteLength(actual) !== Buffer.byteLength(bearer) ||
    !timingSafeEqual(Buffer.from(actual), Buffer.from(bearer))
  ) {
    return Response.json(
      { error: { code: "forbidden", message: "未授权的内部服务调用。" } },
      { status: 403, headers },
    );
  }

  try {
    const { op } = await routeContext.params;
    const body = envelopeSchema.parse(await readJson(request, 131_072));
    const data = await executeInternalSemanticOp(op, body.context, body.payload);
    return Response.json(data, { status: 200, headers });
  } catch (error) {
    if (error instanceof z.ZodError) {
      return Response.json(
        { error: { code: "validation_failed", message: "内部语义请求参数格式不合法。" } },
        { status: 422, headers },
      );
    }
    if (error instanceof ApplicationError) {
      const statusMap: Record<string, number> = {
        unauthenticated: 401,
        forbidden: 403,
        not_found: 404,
        conflict: 409,
        validation_failed: 422,
        unavailable: 503,
      };
      return Response.json(
        { error: { code: error.code, message: error.message } },
        { status: statusMap[error.code] ?? 500, headers },
      );
    }
    return Response.json(
      { error: { code: "unavailable", message: "内部语义服务暂不可用。" } },
      { status: 503, headers },
    );
  }
}
