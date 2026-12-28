import { useEffect, useState } from "react";
import { Check, CircleHelp, Link2, X } from "lucide-react";
import type { Scenario } from "@/lib/links";
import BenchmarkDialog from "./Benchmarks";
import "./share.css";

export type ShareProps = { onScenario: (id: Scenario) => void; disabled: boolean };

export default function ShareTools({
  onScenario,
  disabled,
  onOpen,
}: ShareProps & { onOpen?: () => void }) {
  const [guide, setGuide] = useState(false);
  const [copied, setCopied] = useState(false);
  const [manual, setManual] = useState("");
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2100);
    return () => clearTimeout(timer);
  }, [copied]);
  async function copy() {
    onOpen?.();
    const url = window.location.href;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      // Some non-secure origins and managed browsers block clipboard writes.
      setManual(url);
    }
  }
  return (
    <div className="share-tools">
      <button
        type="button"
        className="icon"
        disabled={disabled}
        aria-label="Copy link"
        title="Copy link"
        onClick={copy}
      >
        {copied ? <Check /> : <Link2 />}
      </button>
      <button
        type="button"
        className="icon"
        title="Map guide · Guided scenarios & benchmarks"
        aria-label="Map guide"
        aria-expanded={guide}
        onClick={() => {
          onOpen?.();
          setManual("");
          setGuide(true);
        }}
      >
        <CircleHelp />
      </button>
      {copied && (
        <span className="link-toast panel" role="status">
          <Check size={14} />
          Link copied
        </span>
      )}
      {manual && (
        <div
          className="manual-link panel"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setManual("");
            }
          }}
        >
          <input
            aria-label="View link"
            readOnly
            value={manual}
            autoFocus
            onFocus={(e) => e.target.select()}
          />
          <button className="icon" aria-label="Close link" onClick={() => setManual("")}>
            <X />
          </button>
        </div>
      )}
      {guide && <BenchmarkDialog close={() => setGuide(false)} onScenario={onScenario} />}
    </div>
  );
}
