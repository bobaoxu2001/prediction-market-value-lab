import { expect, it } from "vitest";
import robots from "@/app/robots";
import sitemap from "@/app/sitemap";

it("keeps sitemap pages crawlable without crawling every snapshot ID or filter", () => {
  process.env.VERCEL_ENV = "production";
  const { rules } = robots();
  const blocked = (Array.isArray(rules) ? rules[0] : rules).disallow;
  expect(blocked).toEqual(expect.arrayContaining([
    "/market/", "/cost/", "/markets?", "/cost?", "/account", "/api/", "/*&mode=demo",
  ]));
  if (!Array.isArray(blocked)) throw new Error("Expected the production rules");
  for (const entry of sitemap()) {
    const url = new URL(entry.url);
    expect(blocked.some(rule => (url.pathname + url.search).startsWith(rule))).toBe(false);
  }
});

it("disallows crawlers on Preview even without a configured production origin", () => {
  process.env.VERCEL_ENV = "preview";
  expect(robots()).toEqual({ rules: [{ userAgent: "*", disallow: "/" }] });
});
