import { timingSafeEqual } from "node:crypto";

const encoder = new TextEncoder();
const observationFields = [
  "oreum_id", "observed_at", "granule_id", "collection", "aoi_version", "metric_scope",
  "ndvi", "quality_status", "valid_fraction", "valid_pixels", "target_area_m2", "valid_area_m2", "run_id",
].join(",");

function apiError(status: number, error: string, headers: Record<string, string> = {}): Response {
  return Response.json({ error }, { status, headers: { ...headers, "Cache-Control": "no-store" } });
}

function matchesKey(provided: string, expected: string): boolean {
  const providedBytes = encoder.encode(provided);
  const expectedBytes = encoder.encode(expected);
  return providedBytes.length === expectedBytes.length && timingSafeEqual(providedBytes, expectedBytes);
}

function seoulDay(date: string): [string, string] | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const calendarDate = new Date(`${date}T00:00:00Z`);
  if (!Number.isFinite(calendarDate.getTime()) || calendarDate.toISOString().slice(0, 10) !== date) {
    return null;
  }
  const start = new Date(`${date}T00:00:00+09:00`);
  const end = new Date(start.getTime() + 86_400_000);
  return [start.toISOString(), end.toISOString()];
}

function supabaseServerKey(): string | undefined {
  const secretKeys = Deno.env.get("SUPABASE_SECRET_KEYS");
  if (secretKeys) {
    const key = JSON.parse(secretKeys).default;
    if (typeof key === "string" && key) return key;
  }
  return Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
}

Deno.serve(async (request) => {
  if (request.method !== "GET") return apiError(405, "Use GET.", { Allow: "GET" });

  const readerKey = Deno.env.get("NDVI_READ_API_KEY");
  if (!readerKey) return apiError(503, "NDVI API is unavailable.");
  if (!matchesKey(request.headers.get("X-API-Key") ?? "", readerKey)) {
    return apiError(401, "Invalid or missing API key.");
  }

  const filters = new URL(request.url).searchParams;
  const date = filters.get("date");
  const latestValid = filters.get("latest_valid") === "true";
  if (latestValid && date !== null) return apiError(400, "Use date or latest_valid, one at a time.");
  const day = date === null ? null : seoulDay(date);
  if (date !== null && !day) return apiError(400, "Use a valid YYYY-MM-DD date in Korea Standard Time.");

  const scope = filters.get("metric_scope");
  if (scope !== null && scope !== "all_land" && scope !== "mapped_vegetation") {
    return apiError(400, "Use all_land or mapped_vegetation for metric_scope.");
  }

  const limit = Number(filters.get("limit") ?? "500");
  const offset = Number(filters.get("offset") ?? "0");
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 1000 || !Number.isSafeInteger(offset) || offset < 0) {
    return apiError(400, "Use a limit from 1 to 1000 and a nonnegative offset.");
  }

  try {
    const projectUrl = Deno.env.get("SUPABASE_URL");
    const serverKey = supabaseServerKey();
    if (!projectUrl || !serverKey) return apiError(503, "NDVI API is unavailable.");

    const table = latestValid ? "oreum_ndvi_latest_valid" : "oreum_ndvi_observations";
    const query = new URL(`/rest/v1/${table}`, projectUrl);
    query.search = new URLSearchParams({
      select: observationFields,
      order: "observed_at.desc,oreum_id.asc,granule_id.asc,aoi_version.asc,metric_scope.asc",
      limit: String(limit),
      offset: String(offset),
    }).toString();
    if (day) {
      query.searchParams.append("observed_at", `gte.${day[0]}`);
      query.searchParams.append("observed_at", `lt.${day[1]}`);
    }
    const oreumId = filters.get("oreum_id");
    if (oreumId) query.searchParams.set("oreum_id", `eq.${oreumId}`);
    if (scope) query.searchParams.set("metric_scope", `eq.${scope}`);

    const headers = new Headers({ apikey: serverKey, Prefer: "count=exact" });
    if (serverKey.startsWith("eyJ")) headers.set("Authorization", `Bearer ${serverKey}`);
    const result = await fetch(query, { headers, redirect: "error", signal: AbortSignal.timeout(10_000) });
    if (!result.ok) return apiError(502, "Could not fetch NDVI observations.");

    const responseHeaders = new Headers({ "Content-Type": "application/json", "Cache-Control": "no-store" });
    const range = result.headers.get("Content-Range");
    if (range) responseHeaders.set("Content-Range", range);
    return new Response(result.body, { headers: responseHeaders });
  } catch {
    return apiError(502, "Could not fetch NDVI observations.");
  }
});
