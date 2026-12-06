import React, { useEffect, useRef, useState } from "react";
import { Download, FileText, History, Play, Printer, Square } from "lucide-react";
import { api } from "../api";
import { Candidate, ConsoleSnapshot, EventRecord, Mission, Pose } from "../types";

interface ReplayData {
  mission: Mission;
  trail: Pose[];
  candidates: Candidate[];
  events: EventRecord[];
}

export const MissionsPage: React.FC<{ snapshot: ConsoleSnapshot | null }> = ({ snapshot }) => {
  const [missions, setMissions] = useState<Mission[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [replay, setReplay] = useState<ReplayData | null>(null);
  const [progress, setProgress] = useState(100);
  const [name, setName] = useState("SAR-Trial");
  const [category, setCategory] = useState<"standard" | "teleop_baseline" | "assisted_run">("standard");
  const [notes, setNotes] = useState("");
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const loadMissions = async () => {
    const list = (await api.listMissions()) as Mission[];
    setMissions(list);
    if (!selectedId && list.length > 0) {
      setSelectedId(list[0].id);
    }
  };

  useEffect(() => {
    loadMissions().catch(() => {});
  }, [snapshot?.mission?.id]);

  useEffect(() => {
    if (!selectedId) return;
    api
      .replayMission(selectedId)
      .then((d) => {
        setReplay(d as ReplayData);
        setProgress(100);
      })
      .catch(() => {});
  }, [selectedId]);

  // Draw replay canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !replay) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.fillStyle = "#090d16";
    ctx.fillRect(0, 0, w, h);

    const startT = replay.mission.start_t;
    const endT = replay.mission.end_t || (replay.trail.length ? replay.trail[replay.trail.length - 1].t : startT + 1);
    const cutoffT = startT + ((endT - startT) * progress) / 100;

    const visibleTrail = replay.trail.filter((p) => p.t <= cutoffT);
    const visibleCands = replay.candidates.filter((c) => c.t_first <= cutoffT);

    const worldW = 12;
    const worldH = 10;
    const pad = 24;
    const scale = Math.min((w - pad * 2) / worldW, (h - pad * 2) / worldH);
    const toPx = (mx: number, my: number): [number, number] => [pad + mx * scale, h - pad - my * scale];

    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 1;
    for (let x = 0; x <= worldW; x++) {
      const [px] = toPx(x, 0);
      ctx.beginPath();
      ctx.moveTo(px, pad);
      ctx.lineTo(px, h - pad);
      ctx.stroke();
    }
    for (let y = 0; y <= worldH; y++) {
      const [, py] = toPx(0, y);
      ctx.beginPath();
      ctx.moveTo(pad, py);
      ctx.lineTo(w - pad, py);
      ctx.stroke();
    }

    if (visibleTrail.length > 1) {
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2;
      ctx.beginPath();
      visibleTrail.forEach((p, idx) => {
        const [px, py] = toPx(p.x, p.y);
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
    }

    if (visibleTrail.length > 0) {
      const last = visibleTrail[visibleTrail.length - 1];
      const [rx, ry] = toPx(last.x, last.y);
      ctx.fillStyle = "#22d3ee";
      ctx.beginPath();
      ctx.arc(rx, ry, 6, 0, Math.PI * 2);
      ctx.fill();
    }

    visibleCands.forEach((c) => {
      const [cx, cy] = toPx(c.x, c.y);
      ctx.strokeStyle = "#f59e0b";
      ctx.beginPath();
      ctx.arc(cx, cy, Math.max(8, c.uncertainty_m * scale), 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = c.state === "OPERATOR_CONFIRMED" ? "#22c55e" : "#f59e0b";
      ctx.beginPath();
      ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#f8fafc";
      ctx.font = "bold 11px monospace";
      ctx.fillText(c.id, cx + 8, cy - 4);
    });
  }, [replay, progress]);

  const startNew = async () => {
    await api.startMission(name || "Mission", category, notes);
    await loadMissions();
  };

  const stopActive = async () => {
    await api.stopMission();
    await loadMissions();
  };

  const replayCutoff = replay
    ? replay.mission.start_t +
      (((replay.mission.end_t || Date.now() / 1000) - replay.mission.start_t) * progress) / 100
    : 0;

  return (
    <div className="space-y-4">
      {/* Start/Stop Mission Card */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 no-print">
        <h1 className="text-base font-bold text-slate-100 mb-3 flex items-center gap-2">
          <History className="w-5 h-5 text-sky-400" />
          Mission Management, Replay & Report Export
        </h1>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Mission name"
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 w-48"
          />
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value as any)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100"
          >
            <option value="standard">Standard Run</option>
            <option value="teleop_baseline">Teleoperation Baseline Run</option>
            <option value="assisted_run">Assisted Run</option>
          </select>
          <input
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Notes (arena, conditions...)"
            className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 flex-1 min-w-[200px]"
          />
          {!snapshot?.mission ? (
            <button
              onClick={startNew}
              className="px-4 py-2 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white font-bold text-sm flex items-center gap-1.5 min-h-[42px]"
            >
              <Play className="w-4 h-4" /> Start Mission
            </button>
          ) : (
            <button
              onClick={stopActive}
              className="px-4 py-2 rounded-lg bg-rose-700 hover:bg-rose-600 text-white font-bold text-sm flex items-center gap-1.5 min-h-[42px]"
            >
              <Square className="w-4 h-4" /> Stop Active Mission
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Mission List */}
        <div className="lg:col-span-4 bg-slate-900 border border-slate-800 rounded-xl p-3 space-y-2 no-print">
          <div className="text-xs font-bold uppercase text-slate-400">Recorded Missions</div>
          {missions.length === 0 ? (
            <div className="text-xs font-mono text-slate-500 py-4">No missions recorded yet.</div>
          ) : (
            missions.map((m) => (
              <button
                key={m.id}
                onClick={() => setSelectedId(m.id)}
                className={`w-full text-left p-2.5 rounded-lg border transition ${
                  selectedId === m.id
                    ? "bg-slate-800 border-sky-500"
                    : "bg-slate-950 border-slate-800 hover:border-slate-600"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-sm text-slate-100">{m.name}</span>
                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                    {m.status}
                  </span>
                </div>
                <div className="text-[11px] font-mono text-slate-400 mt-1">
                  {m.run_category} • {new Date(m.start_t * 1000).toLocaleString()} •{" "}
                  {m.simulated ? "SIMULATED" : "HARDWARE"}
                </div>
              </button>
            ))
          )}
        </div>

        {/* Replay & Printable Report */}
        <div className="lg:col-span-8 bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-4 print-card">
          {!replay ? (
            <div className="text-sm font-mono text-slate-400 py-8 text-center">
              Select a mission to replay or export its report.
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
                <div>
                  <h2 className="text-lg font-bold">
                    Mission Report: {replay.mission.name}{" "}
                    {replay.mission.simulated && (
                      <span className="ml-2 text-xs font-mono px-2 py-0.5 rounded bg-amber-600 text-slate-950">
                        SIMULATED DATA
                      </span>
                    )}
                  </h2>
                  <div className="text-xs font-mono text-slate-400">
                    ID: {replay.mission.id} • Category: {replay.mission.run_category} • Area covered:{" "}
                    {replay.mission.area_covered_m2} m² • Mode: {replay.mission.deployment_mode}
                  </div>
                </div>

                <div className="flex flex-wrap gap-2 no-print">
                  <a
                    href={`/api/missions/${replay.mission.id}/export.json`}
                    className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold flex items-center gap-1.5 border border-slate-600"
                  >
                    <Download className="w-3.5 h-3.5" /> JSON
                  </a>
                  <a
                    href={`/api/missions/${replay.mission.id}/export.csv`}
                    className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold flex items-center gap-1.5 border border-slate-600"
                  >
                    <FileText className="w-3.5 h-3.5" /> CSV
                  </a>
                  <button
                    onClick={() => window.print()}
                    className="px-3 py-2 rounded-lg bg-sky-700 hover:bg-sky-600 text-white text-xs font-semibold flex items-center gap-1.5"
                  >
                    <Printer className="w-3.5 h-3.5" /> Print Report
                  </button>
                </div>
              </div>

              {/* Scrubber */}
              <div className="no-print bg-slate-950 border border-slate-800 rounded-lg p-3">
                <div className="flex justify-between text-xs font-mono text-slate-300 mb-1">
                  <span>Replay Scrubber ({progress}%)</span>
                  <span>Cutoff: {new Date(replayCutoff * 1000).toLocaleTimeString()}</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={progress}
                  onChange={(e) => setProgress(Number(e.target.value))}
                  className="w-full accent-sky-500"
                />
              </div>

              <canvas
                ref={canvasRef}
                width={640}
                height={320}
                className="w-full h-64 bg-slate-950 rounded-lg border border-slate-800"
              />

              {/* Candidates with Evidence Images */}
              <div>
                <h3 className="text-sm font-bold uppercase text-slate-300 mb-2">
                  Candidates ({replay.candidates.length})
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {replay.candidates.map((c) => (
                    <div key={c.id} className="bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs space-y-1.5 print-card">
                      <div className="flex justify-between font-mono font-bold">
                        <span>{c.id} — {c.state === "OPERATOR_CONFIRMED" ? "Operator-confirmed" : c.state}</span>
                        <span>{(c.confidence * 100).toFixed(1)}%</span>
                      </div>
                      <div className="font-mono text-slate-400">
                        Estimated pos: ({c.x.toFixed(2)}m, {c.y.toFixed(2)}m) ±{c.uncertainty_m.toFixed(2)}m
                      </div>
                      {c.snapshot_path && (
                        <img
                          src={c.snapshot_path}
                          alt={c.id}
                          className="w-full h-32 object-contain bg-black rounded border border-slate-800"
                        />
                      )}
                      {c.operator_note && <div className="italic text-slate-300">Note: {c.operator_note}</div>}
                    </div>
                  ))}
                </div>
              </div>

              {/* Event Timeline */}
              <div>
                <h3 className="text-sm font-bold uppercase text-slate-300 mb-2">
                  Event Timeline ({replay.events.filter((e) => e.t <= replayCutoff).length})
                </h3>
                <div className="max-h-60 overflow-y-auto bg-slate-950 border border-slate-800 rounded-lg p-2 font-mono text-[11px] space-y-1 print-card">
                  {replay.events
                    .filter((e) => e.t <= replayCutoff)
                    .map((e, i) => (
                      <div key={e.id ?? i} className="flex flex-wrap gap-2">
                        <span className="text-slate-500">{new Date(e.t * 1000).toLocaleTimeString()}</span>
                        <span className="text-sky-400 font-bold">[{e.event_type}]</span>
                        <span>{e.message}</span>
                        {e.simulated && <span className="text-amber-500">(simulated=true)</span>}
                      </div>
                    ))}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
