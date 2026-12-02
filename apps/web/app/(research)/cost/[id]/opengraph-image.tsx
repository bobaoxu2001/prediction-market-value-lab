import { ImageResponse } from "next/og";

// The image route receives no side, size or data mode. The link metadata and
// native share text carry the corresponding estimate for the selected ticket.
export const alt = "PMVL contract entry-cost estimator";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

const INK = "#E9ECF0";
const MUTED = "#9BA3AF";
const BG = "#0C0E12";

function CostCard() {
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        background: BG,
        padding: "64px 72px",
        fontFamily: "sans-serif",
      }}
    >
      <div
        style={{
          display: "flex",
          fontSize: 22,
          letterSpacing: 2,
          color: MUTED,
          textTransform: "uppercase",
        }}
      >
        Prediction Market Value Lab
      </div>
      <div style={{ display: "flex", fontSize: 54, color: INK, maxWidth: 1020 }}>
        Contract entry-cost estimate
      </div>
      <div style={{ display: "flex", fontSize: 24, color: MUTED }}>Open the result for the selected side, size, quote time and fee assumptions.</div>
    </div>
  );
}

export default function Image() {
  return new ImageResponse(<CostCard />, size);
}
