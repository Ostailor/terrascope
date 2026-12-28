import { Check, ChevronDown, ChevronUp, LoaderCircle, Pentagon, Undo2, X } from "lucide-react";
import { useState, useRef, useEffect } from "react";
import type { useAnalysis } from "@/lib/use-analysis";

export function SketchTools({ analysis: a }: { analysis: ReturnType<typeof useAnalysis> }) {
  if (a.drawing)
    return (
      <div className="sketch-tools panel">
        <div className="sketch-caption">
          <Pentagon size={19} />
          <div>
            <strong>Click points on the globe to draw a region</strong>
            <div>Double-click or press Finish to analyze · Esc to cancel</div>
          </div>
        </div>
        <div className="sketch-actions">
          <span className="numeric">{a.vertices.length} / 512</span>
          <button
            className="icon"
            aria-label="Undo vertex"
            title="Undo vertex"
            disabled={!a.vertices.length}
            onClick={a.undo}
          >
            <Undo2 size={15} />
          </button>
          <button className="finish" disabled={a.vertices.length < 3} onClick={a.finish}>
            <Check size={15} />
            Finish
          </button>
          <button className="icon" aria-label="Cancel drawing" onClick={a.clear}>
            <X />
          </button>
        </div>
        {a.error && (
          <div className="sketch-warning" role="alert">
            {a.error}
          </div>
        )}
      </div>
    );
  if (a.busy || a.error)
    return (
      <div role="status" className="map-message panel">
        {a.busy ? (
          <>
            <LoaderCircle className="animate-spin" size={16} />
            Analyzing land cells…
          </>
        ) : (
          a.error
        )}
        <button aria-label="Dismiss" className="icon" onClick={a.clear}>
          <X />
        </button>
      </div>
    );
  return null;
}

export function Foldout({
  title,
  children,
  className,
}: {
  title: string;
  children: React.ReactNode;
  className: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    function closeOutside(e: PointerEvent) {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    }
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape" && !document.querySelector("dialog[open]")) {
        e.preventDefault();
        setOpen(false);
      }
    }
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  return (
    <div ref={ref} className={className}>
      <button aria-expanded={open} onClick={() => setOpen(!open)} className="foldout-button panel">
        {title}
        {open ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {open && children}
    </div>
  );
}
