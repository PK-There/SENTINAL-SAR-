import React, { useState } from "react";
import { CheckCircle2, Eye, HelpCircle, XCircle } from "lucide-react";
import { api } from "../api";
import { Candidate } from "../types";

interface CandidatePanelProps {
  candidates: Candidate[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const STATE_BADGE: Record<string, { label: string; cls: string }> = {
  NO_EVIDENCE: { label: "NO EVIDENCE", cls: "bg-slate-800 text-slate-300 border-slate-600" },
  POSSIBLE_HUMAN: { label: "POSSIBLE HUMAN (Candidate)", cls: "bg-amber-950/70 text-amber-300 border-amber-600" },
  POTENTIAL_SURVIVOR_HIGH: {
    label: "POTENTIAL SURVIVOR HIGH (Candidate)",
    cls: "bg-orange-950/80 text-orange-300 border-orange-500",
  },
  OPERATOR_CONFIRMED: { label: "Operator-confirmed", cls: "bg-emerald-950/80 text-emerald-300 border-emerald-500" },
  OPERATOR_REJECTED: { label: "Operator-rejected", cls: "bg-red-950/80 text-red-300 border-red-600" },
};

export const CandidatePanel: React.FC<CandidatePanelProps> = ({ candidates, selectedId, onSelect }) => {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const selected = candidates.find((c) => c.id === selectedId) || candidates[0] || null;

  const handleAction = async (action: "confirm" | "reject" | "inspect") => {
    if (!selected) return;
    setBusy(true);
    try {
      await api.candidateAction(selected.id, action, note);
      setNote("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <HelpCircle className="w-4 h-4 text-amber-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">
            Selected Candidate & Review
          </h2>
        </div>
        <span className="text-xs font-mono text-slate-400">{candidates.length} candidate(s)</span>
      </div>

      {/* Candidate List */}
      <div className="flex gap-2 overflow-x-auto pb-1">
        {candidates.length === 0 ? (
          <div className="text-xs font-mono text-slate-500 py-2">
            No potential survivor candidates flagged yet.
          </div>
        ) : (
          candidates.map((c) => {
            const active = selected?.id === c.id;
            const badge = STATE_BADGE[c.state] || STATE_BADGE.NO_EVIDENCE;
            return (
              <button
                key={c.id}
                onClick={() => onSelect(c.id)}
                className={`shrink-0 text-left px-3 py-2 rounded-lg border transition min-h-[44px] ${
                  active ? "bg-slate-800 border-sky-500" : "bg-slate-950 border-slate-800 hover:border-slate-600"
                }`}
              >
                <div className="flex items-center gap-2">
                  <span className="font-mono font-bold text-sm text-slate-100">{c.id}</span>
                  <span className="text-xs font-mono text-amber-300">{Math.round(c.confidence * 100)}%</span>
                </div>
                <div className={`mt-0.5 text-[10px] font-mono px-1.5 py-0.5 rounded border inline-block ${badge.cls}`}>
                  {badge.label}
                </div>
              </button>
            );
          })
        )}
      </div>

      {/* Selected Candidate Inspector */}
      {selected && (
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 flex flex-col gap-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex items-center gap-2">
                <span className="font-mono font-bold text-base text-slate-100">{selected.id}</span>
                <span
                  className={`text-xs font-mono px-2 py-0.5 rounded border ${
                    (STATE_BADGE[selected.state] || STATE_BADGE.NO_EVIDENCE).cls
                  }`}
                >
                  {(STATE_BADGE[selected.state] || STATE_BADGE.NO_EVIDENCE).label}
                </span>
                {selected.simulated && (
                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-900/50 text-amber-300 border border-amber-700">
                    simulated=true
                  </span>
                )}
              </div>
              <div className="text-xs font-mono text-slate-400 mt-1">
                {selected.position_label} pos: ({selected.x.toFixed(2)}m, {selected.y.toFixed(2)}m) ±
                {selected.uncertainty_m.toFixed(2)}m • First:{" "}
                {new Date(selected.t_first * 1000).toLocaleTimeString()}
              </div>
            </div>
            <div className="text-right font-mono">
              <div className="text-xs text-slate-400">Fused Score</div>
              <div className="text-lg font-bold text-amber-300">{(selected.confidence * 100).toFixed(1)}%</div>
            </div>
          </div>

          {selected.snapshot_path && (
            <img
              src={selected.snapshot_path}
              alt={`Candidate ${selected.id} snapshot`}
              className="w-full max-h-44 object-contain rounded border border-slate-800 bg-black"
            />
          )}

          {/* Per-sensor Evidence Bars + Why Flagged */}
          <div>
            <div className="text-xs font-semibold text-slate-300 uppercase mb-1.5">
              Why Flagged — Per-Sensor Evidence (weights illustrative, not validated)
            </div>
            <div className="space-y-2">
              {selected.evidence.map((ev, idx) => (
                <div key={idx} className="bg-slate-900/80 border border-slate-800 rounded p-2 text-xs">
                  <div className="flex items-center justify-between font-mono mb-1">
                    <span className="font-bold uppercase text-slate-200">{ev.sensor}</span>
                    <span className="text-slate-400">
                      val={ev.value.toFixed(2)} | wt={ev.weight_used.toFixed(2)} | health={ev.health} |{" "}
                      {new Date(ev.t * 1000).toLocaleTimeString()}
                    </span>
                  </div>
                  <div className="w-full h-2 bg-slate-800 rounded overflow-hidden">
                    <div
                      className={`h-full ${
                        ev.health !== "OK" ? "bg-red-500" : ev.sensor === "camera" ? "bg-sky-400" : "bg-amber-400"
                      }`}
                      style={{ width: `${Math.round(ev.value * 100)}%` }}
                    />
                  </div>
                  <div className="text-[11px] text-slate-400 mt-1">{ev.note}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Operator Decision Controls */}
          <div className="border-t border-slate-800 pt-2.5 flex flex-col gap-2">
            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Operator note (stored with confirmation/rejection label)..."
              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-slate-100"
            />
            <div className="grid grid-cols-3 gap-2">
              <button
                disabled={busy}
                onClick={() => handleAction("confirm")}
                className="min-h-[46px] rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white font-bold text-xs sm:text-sm flex items-center justify-center gap-1.5"
              >
                <CheckCircle2 className="w-4 h-4" />
                Confirm
              </button>
              <button
                disabled={busy}
                onClick={() => handleAction("reject")}
                className="min-h-[46px] rounded-lg bg-red-700 hover:bg-red-600 text-white font-bold text-xs sm:text-sm flex items-center justify-center gap-1.5"
              >
                <XCircle className="w-4 h-4" />
                Reject
              </button>
              <button
                disabled={busy}
                onClick={() => handleAction("inspect")}
                className="min-h-[46px] rounded-lg bg-slate-700 hover:bg-slate-600 text-slate-100 font-bold text-xs sm:text-sm flex items-center justify-center gap-1.5"
              >
                <Eye className="w-4 h-4" />
                Inspect
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
