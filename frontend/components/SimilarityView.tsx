import { Fingerprint, LoaderCircle, PanelRightOpen } from "lucide-react";
import type { useAnalogs } from "@/lib/use-analogs";
import SimilarityDrawer from "./SimilarityDrawer";
import Comparison from "./Comparison";
import "./orbit.css";

type Props = { orbit: ReturnType<typeof useAnalogs>; open: boolean; setOpen: (v: boolean) => void };

export default function SimilarityView({ orbit: a, open, setOpen }: Props) {
  const result = a.result;
  const fromDeposit = a.comparison?.source.h3_index === result?.query_cell.h3_index;
  return (
    <>
      {result &&
        (!open ? (
          <button className="open-drawer panel" onClick={() => setOpen(true)}>
            <PanelRightOpen size={17} />
            Show matches
          </button>
        ) : a.comparison ? (
          <Comparison
            comparison={a.comparison}
            onClose={a.back}
            onSwap={a.swap}
            onFly={a.fly}
            onOrbit={a.showOrbit}
            sourceName={fromDeposit ? result.query_deposit?.name : undefined}
          />
        ) : (
          <SimilarityDrawer
            key={result.query_cell.h3_index}
            result={result}
            filters={a.filters}
            onFilters={a.changeFilters}
            onOrbit={a.showOrbit}
            onHover={a.setHovered}
            selected={a.selected}
            onCompare={a.compare}
            onFly={a.fly}
            onCollapse={() => setOpen(false)}
          />
        ))}
      {(a.busy || a.error) && (
        <div className="panel map-message" role="status">
          {a.busy ? (
            <>
              <LoaderCircle size={15} className="animate-spin" />
              Searching geology…
            </>
          ) : (
            a.error
          )}
        </div>
      )}
      <div className="orbit-key panel">
        <strong>
          <Fingerprint size={16} />
          Geological similarity
        </strong>
        <div>
          <span>Source</span>
          <span>Known site</span>
          <span>Unexplored</span>
        </div>
        <p>Click land to find a new reference cell.</p>
      </div>
    </>
  );
}
