import { afterEach, expect, it, vi } from "vitest";
import { API_BASE, apiGet } from "@/lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it.each([
  { context: "Compose server", internal: "http://api:8000", browser: false, expected: "http://api:8000" },
  { context: "standalone server", internal: undefined, browser: false, expected: API_BASE },
  { context: "browser", internal: "http://api:8000", browser: true, expected: API_BASE },
])("uses the reachable API origin in the $context", async ({ internal, browser, expected }) => {
  vi.stubEnv("API_INTERNAL_BASE", internal);
  if (browser) vi.stubGlobal("window", {});
  const envelope = { data: [], data_mode: "live", disclaimer: "" };
  const fetch = vi.fn().mockResolvedValue(Response.json(envelope));
  vi.stubGlobal("fetch", fetch);

  expect(await apiGet("/markets?limit=1")).toEqual(envelope);
  expect(fetch).toHaveBeenCalledWith(`${expected}/markets?limit=1`, { cache: "no-store" });
});
