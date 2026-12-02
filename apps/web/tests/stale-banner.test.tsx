// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SnapshotBanner } from "@/components/ui";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-08-13T12:00:00Z"));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("research freshness banner", () => {
  it("blocks a live-labelled surface from looking current when ingestion is stale", () => {
    render(
      <SnapshotBanner
        active={false}
        staleLiveData
        latestQuoteAt="2026-08-13T10:00:00Z"
      />,
    );

    expect(screen.getByRole("status").textContent).toMatch(/recorded data is stale/i);
    expect(screen.getByRole("status").textContent).toMatch(/treat every research surface as historical/i);
  });

  it("stays out of the way when a live pipeline is actually fresh", () => {
    const { container } = render(
      <SnapshotBanner
        active={false}
        staleLiveData={false}
        latestQuoteAt="2026-08-13T11:45:00Z"
      />,
    );

    expect(container.textContent).toBe("");
  });

  it("shows venue-specific coverage for the frozen snapshot", () => {
    render(<SnapshotBanner active venueCoverage={[
      { platform: "kalshi", market_count: 2, latest_observed_at: "2026-08-12T11:00:00Z" },
      { platform: "polymarket", market_count: 0, latest_observed_at: null },
    ]} />);
    const venues = screen.getByRole("list", { name: "Recorded venue ask quotes" });
    expect(venues.textContent).toMatch(/Kalshi.*2 markets.*Aug 12, 2026.*11:00 UTC/);
    expect(venues.textContent).toMatch(/Polymarket.*No timestamped asks recorded/);
    expect(screen.getByRole("link", { name: "View system status" }).getAttribute("href")).toBe("/system");
  });

  it("explains an unknown quote time when the system API cannot confirm freshness", () => {
    render(<SnapshotBanner freshnessUnknown />);
    expect(screen.getByRole("status").textContent).toMatch(/quote freshness unavailable/i);
  });

  it("always labels a frozen snapshot", () => {
    render(<SnapshotBanner active latestQuoteAt="2026-08-13T11:59:00Z" />);

    expect(screen.getByRole("status").textContent).toMatch(/research snapshot/i);
  });
});
