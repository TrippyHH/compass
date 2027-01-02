import { handleMemoryOps } from "@/server/http/memory-ops-handler";
export const runtime = "nodejs";
async function handle(request: Request, context: { params: Promise<{ path: string[] }> }) {
  return handleMemoryOps(request, (await context.params).path);
}
export { handle as GET, handle as POST, handle as PATCH };
