import React, { useEffect, useState } from "react";
import { ClipboardCheck, Download, Image as ImageIcon, MapPin } from "lucide-react";
import { api } from "../api";
import { TestBenchRow, TestStatus } from "../types";

const STATUS_OPTIONS: TestStatus[] = ["NOT MEASURED", "PASSED", "FAILED", "PARTIAL"];

function computeVariance(target: string, measured: string): string {
  const tMatch = target.match(/-?\d+(?:\.\d+)?/);
  const mMatch = measured.match(/-?\d+(?:\.\d+)?/);
  if (!tMatch || !mMatch) return "";
  const tv = parseFloat(tMatch[0]);
  const mv = parseFloat(mMatch[0]);
  if (!tv) return "";
  const pct = ((mv - tv) / Math.abs(tv)) * 100;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
}

export const TestBenchPage: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [trueX, setTrueX] = useState("");
  const [trueY, setTrueY] = useState("");
  const [candId, setCandId] = useState("");
  const [baselineId, setBaselineId] = useState("");
  const [assistedId, setAssistedId] = useState("");

  const load = async (bId = baselineId, aId = assistedId) => {
    const res = await api.getTestBench({
      baseline_id: bId || undefined,
      assisted_id: aId || undefined,
    });
    setData(res);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const handleRowChange = async (rowId: string, field: string, value: string) => {
    await api.updateTestBenchRow(rowId, { [field]: value });
    await load();
  };

  const handleLocCheck = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!trueX || !trueY) return;
    await api.addLocalisationCheck({
      true_x: parseFloat(trueX),
      true_y: parseFloat(trueY),
      candidate_id: candId || undefined,
    });
    setTrueX("");
    setTrueY("");
    setCandId("");
    await load();
  };

  const auto = data?.auto_metrics || {};
  const fmt = (v: number | null | undefined, unit = "") =>
    v === null || v === undefined ? "Not measured" : `${v}${unit}`;

  const comp = data?.comparison;
  const missions: Array<{ id: string; name: string; run_category: string }> = comp?.missions || [];

  return (
    <div className="space-y-4">
      {/* Header & Exports */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-base font-bold text-slate-100 flex items-center gap-2">
            <ClipboardCheck className="w-5 h-5 text-emerald-400" />
            Stage 3 Test Bench & Validation Matrix
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            All unmeasured cells stay blank/NOT MEASURED. Never fabricates targets or validation numbers.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <a
            href="/api/test-bench/export.csv"
            className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-xs font-bold flex items-center gap-1.5 min-h-[42px]"
          >
            <Download className="w-4 h-4" /> Export CSV
          </a>
          <a
            href="/api/test-bench/export.png"
            className="px-3.5 py-2 rounded-lg bg-sky-700 hover:bg-sky-600 text-white text-xs font-bold flex items-center gap-1.5 min-h-[42px]"
          >
            <ImageIcon className="w-4 h-4" /> Export PNG
          </a>
        </div>
      </div>

      {/* Autonomy Gate Status */}
      {data && (
        <div
          className={`rounded-xl border p-3 text-xs font-mono ${
            data.autonomy_prereqs_passed
              ? "bg-emerald-950/40 border-emerald-700 text-emerald-300"
              : "bg-amber-950/30 border-amber-700/60 text-amber-300"
          }`}
        >
          {data.autonomy_prereqs_passed
            ? "SUPERVISED AUTONOMY UNLOCKED: All required Stage 3 safety prerequisites marked PASSED."
            : `SUPERVISED AUTONOMY LOCKED until prerequisite rows pass: ${data.unmet_autonomy_prereqs.join(" | ")}`}
        </div>
      )}

      {/* Auto-Computed Metrics */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <div className="text-xs font-bold uppercase text-slate-300">
          Auto-Computed Metrics {auto.mission_name ? `(Mission: ${auto.mission_name})` : ""}
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-5 gap-2.5 text-xs">
          {[
            ["Detection Latency", fmt(auto.detection_latency_ms, " ms")],
            ["Detector FPS", fmt(auto.detector_fps, " FPS")],
            ["Camera FPS / Lat", auto.camera_fps != null ? `${auto.camera_fps} FPS / ${auto.camera_latency_ms} ms` : "Not measured"],
            ["Precision (from labels)", fmt(auto.precision)],
            ["Recall / F1", auto.f1 != null ? `${auto.recall} / ${auto.f1}` : "Not measured"],
            ["Localisation Error", fmt(auto.localisation_error_m, " m")],
            ["Time to 1st Candidate", fmt(auto.time_to_first_candidate_s, " s")],
            ["Area Covered", fmt(auto.area_covered_m2, " m²")],
            ["Stop Time (Link Loss)", fmt(auto.stop_time_link_loss_ms, " ms")],
            ["Stop Time (Cmd Timeout)", fmt(auto.stop_time_cmd_timeout_ms, " ms")],
            ["Mission Runtime", fmt(auto.runtime_s, " s")],
          ].map(([k, v]) => (
            <div key={k} className="bg-slate-950 border border-slate-800 rounded-lg p-2.5">
              <div className="text-slate-400 text-[11px]">{k}</div>
              <div className="font-mono font-bold text-slate-100 mt-0.5">{v}</div>
            </div>
          ))}
        </div>

        {/* Enter Ground-Truth Position for Localisation Error */}
        <form onSubmit={handleLocCheck} className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-800 text-xs">
          <MapPin className="w-4 h-4 text-sky-400" />
          <span className="font-semibold text-slate-300">Localisation Ground-Truth Check:</span>
          <input
            type="number"
            step="0.01"
            value={trueX}
            onChange={(e) => setTrueX(e.target.value)}
            placeholder="True X (m)"
            className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 w-28"
          />
          <input
            type="number"
            step="0.01"
            value={trueY}
            onChange={(e) => setTrueY(e.target.value)}
            placeholder="True Y (m)"
            className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 w-28"
          />
          <input
            type="text"
            value={candId}
            onChange={(e) => setCandId(e.target.value)}
            placeholder="Candidate ID (optional, else rover pose)"
            className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 w-56"
          />
          <button
            type="submit"
            className="px-3 py-1.5 rounded bg-sky-700 hover:bg-sky-600 text-white font-semibold"
          >
            Compute Error
          </button>
        </form>
      </div>

      {/* 14-Row Preloaded Validation Matrix */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="border-b border-slate-700 text-slate-400 uppercase font-mono">
              <th className="py-2 pr-3">#</th>
              <th className="py-2 pr-3 min-w-[230px]">Procedure</th>
              <th className="py-2 pr-3 min-w-[110px]">Target (TBD)</th>
              <th className="py-2 pr-3 min-w-[120px]">Measured</th>
              <th className="py-2 pr-3">Variance %</th>
              <th className="py-2 pr-3 min-w-[140px]">Status</th>
              <th className="py-2 pr-3 min-w-[115px]">Date</th>
              <th className="py-2 pr-3 min-w-[100px]">Operator</th>
              <th className="py-2 min-w-[180px]">Notes</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {(data?.rows || []).map((r: TestBenchRow) => {
              const variance = computeVariance(r.target, r.measured);
              return (
                <tr key={r.id} className="hover:bg-slate-800/40">
                  <td className="py-2 pr-3 font-mono text-slate-500">{r.row_order}</td>
                  <td className="py-2 pr-3 font-medium text-slate-100">
                    {r.procedure}
                    {r.is_autonomy_prereq && (
                      <span className="ml-1.5 text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-950 text-sky-300 border border-sky-800">
                        AUTONOMY PREREQ
                      </span>
                    )}
                  </td>
                  <td className="py-2 pr-3">
                    <input
                      type="text"
                      defaultValue={r.target}
                      placeholder="TBD"
                      onBlur={(e) => e.target.value !== r.target && handleRowChange(r.id, "target", e.target.value)}
                      className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono"
                    />
                  </td>
                  <td className="py-2 pr-3">
                    <input
                      type="text"
                      defaultValue={r.measured}
                      onBlur={(e) => e.target.value !== r.measured && handleRowChange(r.id, "measured", e.target.value)}
                      className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono"
                    />
                  </td>
                  <td className="py-2 pr-3 font-mono text-slate-300">{variance}</td>
                  <td className="py-2 pr-3">
                    <select
                      value={r.status}
                      onChange={(e) => handleRowChange(r.id, "status", e.target.value)}
                      className={`w-full rounded px-2 py-1 font-mono font-bold border ${
                        r.status === "PASSED"
                          ? "bg-emerald-950 border-emerald-700 text-emerald-300"
                          : r.status === "FAILED"
                          ? "bg-red-950 border-red-700 text-red-300"
                          : r.status === "PARTIAL"
                          ? "bg-amber-950 border-amber-700 text-amber-300"
                          : "bg-slate-950 border-slate-700 text-slate-400"
                      }`}
                    >
                      {STATUS_OPTIONS.map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="py-2 pr-3">
                    <input
                      type="text"
                      defaultValue={r.date}
                      placeholder="YYYY-MM-DD"
                      onBlur={(e) => e.target.value !== r.date && handleRowChange(r.id, "date", e.target.value)}
                      className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 font-mono"
                    />
                  </td>
                  <td className="py-2 pr-3">
                    <input
                      type="text"
                      defaultValue={r.operator}
                      onBlur={(e) => e.target.value !== r.operator && handleRowChange(r.id, "operator", e.target.value)}
                      className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1"
                    />
                  </td>
                  <td className="py-2">
                    <input
                      type="text"
                      defaultValue={r.notes}
                      onBlur={(e) => e.target.value !== r.notes && handleRowChange(r.id, "notes", e.target.value)}
                      className="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1"
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Teleop Baseline vs Assisted Run Comparison */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold uppercase text-slate-200">
            Teleoperation Baseline vs Assisted Run Comparison
          </h2>
          <div className="flex flex-wrap gap-2 text-xs">
            <select
              value={baselineId}
              onChange={(e) => {
                setBaselineId(e.target.value);
                load(e.target.value, assistedId);
              }}
              className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5"
            >
              <option value="">Auto: Latest Teleop Baseline</option>
              {missions.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.run_category})
                </option>
              ))}
            </select>
            <select
              value={assistedId}
              onChange={(e) => {
                setAssistedId(e.target.value);
                load(baselineId, e.target.value);
              }}
              className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5"
            >
              <option value="">Auto: Latest Assisted Run</option>
              {missions.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.run_category})
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs font-mono">
          {[
            ["Teleoperation Baseline", comp?.baseline],
            ["Assisted Run", comp?.assisted],
          ].map(([title, run]) => (
            <div key={String(title)} className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1">
              <div className="font-bold text-sky-300 text-sm mb-2">{String(title)}</div>
              {!run ? (
                <div className="text-slate-500">Not measured (record a matching mission run first)</div>
              ) : (
                <>
                  <div>Mission: {run.name} ({run.simulated ? "SIMULATED" : "HARDWARE"})</div>
                  <div>Runtime: {run.runtime_s} s</div>
                  <div>Area Covered: {run.area_covered_m2} m²</div>
                  <div>Candidates: {run.candidates_total} (Confirmed={run.confirmed}, Rejected={run.rejected})</div>
                  <div>Time to 1st Candidate: {run.time_to_first_candidate_s ?? "Not measured"} s</div>
                  <div>Safety Triggers: {run.safety_triggers}</div>
                  <div>Mean Localisation Error: {run.mean_localisation_error_m ?? "Not measured"} m</div>
                </>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
