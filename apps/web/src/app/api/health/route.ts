export const dynamic = "force-dynamic";

export async function GET() {
  try {
    const upstream = await fetch(
      `${process.env.CR_API_ORIGIN ?? "http://127.0.0.1:8000"}/health/ready`,
      { cache: "no-store", signal: AbortSignal.timeout(5000) },
    );
    const body = await upstream.json();
    const requestId = upstream.headers.get("x-request-id") ?? "";
    if (upstream.ok && body.status === "ready" && body.service === "cr-api") {
      return Response.json({ status: "ready", service: "cr-web", api: body.service });
    }
    return Response.json(
      { status: "unavailable", code: "API_NOT_READY", request_id: requestId },
      { status: 503 },
    );
  } catch {
    return Response.json({ status: "unavailable", code: "API_UNREACHABLE" }, { status: 503 });
  }
}
