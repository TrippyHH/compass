import { handleMemory } from "@/server/http/memory-handler";

export const runtime = "nodejs";

async function handle(request: Request, context: { params: Promise<{ path: string[] }> }) {
  return handleMemory(request, (await context.params).path);
}
export { handle as GET, handle as POST, handle as PATCH, handle as DELETE, handle as PUT };
