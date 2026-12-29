import type { MetadataRoute } from "next";

import { absoluteUrl, SITE_URL } from "@/lib/site";

/**
 * Robots rules.
 *
 * Preview deployments are disallowed wholesale. A Preview serves the same
 * content as production from a different hostname, and letting one be indexed
 * splits the site's search identity between two origins - and publishes a
 * deployment URL that was never meant to be public.
 */
export default function robots(): MetadataRoute.Robots {
  const environment = process.env.VERCEL_ENV;
  const isProductionSite =
    environment === "production" || (!environment && SITE_URL.startsWith("http://localhost"));

  if (!isProductionSite) {
    return { rules: [{ userAgent: "*", disallow: "/" }] };
  }

  return {
    rules: [
      {
        userAgent: "*",
        allow: "/",
        // Keep the canonical research pages discoverable. The thousands of
        // snapshot-specific IDs and filter combinations are expensive to render
        // and their meaning can change on the next publication.
        disallow: [
          "/account", "/account/", "/api/", "/sign-in", "/sign-up", "/*?mode=demo", "/*&mode=demo",
          "/market/", "/cost/", "/cost?", "/markets?",
        ],
      },
    ],
    sitemap: absoluteUrl("/sitemap.xml"),
  };
}
