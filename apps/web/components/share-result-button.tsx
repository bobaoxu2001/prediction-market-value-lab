"use client";

import { useState } from "react";

import { trackFunnelEvent } from "@/components/funnel-tracker";

export function ShareResultButton({ title, description }: { title: string; description: string }) {
  const [status, setStatus] = useState("");

  async function share() {
    const url = window.location.href;
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({ title, text: `${title}\n${description}`, url });
        trackFunnelEvent("result_shared", "native_share");
        setStatus("Result shared.");
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          setStatus("");
          return;
        }
        // Sharing can be unsupported for a particular payload even when the API
        // exists. Fall through to a copyable text result in that case.
      }
    }

    try {
      await navigator.clipboard.writeText(`${title}\n${description}\n${url}`);
      trackFunnelEvent("result_shared", "clipboard");
      setStatus("Result and link copied.");
    } catch {
      setStatus("Could not copy automatically. Copy this page’s address from your browser.");
    }
  }

  return (
    <span className="inline-flex items-center gap-2">
      <button type="button" className="btn-quiet" onClick={share}>
        Share result
      </button>
      <span className="t-meta" role="status" aria-live="polite">
        {status}
      </span>
    </span>
  );
}
