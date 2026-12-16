import { documentsHandler } from "@/server/http/documents-handler";

export const runtime = "nodejs";

export async function POST(request: Request, routeContext: { params: Promise<{ op: string }> }) {
  return documentsHandler(request, (await routeContext.params).op);
}
