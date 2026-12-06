import React, { useEffect, useRef, useState } from "react";
import { MapPin, Save, FolderOpen } from "lucide-react";
import { api } from "../api";
import { Candidate, ConsoleSnapshot } from "../types";

interface LiveMapPanelProps {
  snapshot: ConsoleSnapshot | null;
  selectedCandidateId: string | null;
  onSelectCandidate: (id: string) => void;
}

export const LiveMapPanel: React.FC<LiveMapPanelProps> = ({
  snapshot,
  selectedCandidateId,
  onSelectCandidate,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [mapName, setMapName] = useState("sector-map");
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [savedMaps, setSavedMaps] = useState<Array<{ id: string; name: string; data: any }>>([]);
  const [loadedOverlay, setLoadedOverlay] = useState<any | null>(null);

  const refreshMaps = () => {
    api.listMaps().then((m) => setSavedMaps(m as any[])).catch(() => {});
  };

  useEffect(() => {
    refreshMaps();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !snapshot) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Background
    ctx.fillStyle = "#090d16";
    ctx.fillRect(0, 0, w, h);

    const arena = snapshot.map_layers.arena_layout;
    const worldW = arena ? arena.width_m : 14;
    const worldH = arena ? arena.height_m : 12;
    const pad = 26;
    const scale = Math.min((w - pad * 2) / worldW, (h - pad * 2) / worldH);

    const toPx = (mx: number, my: number): [number, number] => [
      pad + mx * scale,
      h - pad - my * scale,
    ];

    // 1m Grid
    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 1;
    for (let gx = 0; gx <= Math.ceil(worldW); gx++) {
      const [px] = toPx(gx, 0);
      ctx.beginPath();
      ctx.moveTo(px, pad);
      ctx.lineTo(px, h - pad);
      ctx.stroke();
    }
    for (let gy = 0; gy <= Math.ceil(worldH); gy++) {
      const [, py] = toPx(0, gy);
      ctx.beginPath();
      ctx.moveTo(pad, py);
      ctx.lineTo(w - pad, py);
      ctx.stroke();
    }

    // SLAM occupancy grid ONLY if enabled
    if (snapshot.map_layers.slam_enabled && snapshot.map_layers.slam_grid) {
      const grid = snapshot.map_layers.slam_grid;
      const cellPx = grid.resolution_m * scale;
      for (let gy = 0; gy < grid.height; gy++) {
        for (let gx = 0; gx < grid.width; gx++) {
          const val = grid.data[gy][gx];
          if (val === -1) continue;
          ctx.fillStyle = val >= 50 ? "rgba(248, 113, 113, 0.45)" : "rgba(56, 189, 248, 0.12)";
          const [px, py] = toPx(gx * grid.resolution_m, (gy + 1) * grid.resolution_m);
          ctx.fillRect(px, py, cellPx, cellPx);
        }
      }
    }

    // Arena walls/obstacles (when simulated)
    if (arena) {
      ctx.strokeStyle = "#475569";
      ctx.lineWidth = 2;
      const [bx0, by0] = toPx(0, worldH);
      ctx.strokeRect(bx0, by0, worldW * scale, worldH * scale);

      ctx.fillStyle = "#334155";
      for (const [x1, y1, x2, y2] of arena.obstacles) {
        const [px1, py1] = toPx(x1, y2);
        ctx.fillRect(px1, py1, (x2 - x1) * scale, (y2 - y1) * scale);
      }
    }

    // Loaded saved map overlay trail (dimmed)
    if (loadedOverlay?.trail?.length) {
      ctx.strokeStyle = "rgba(168, 85, 247, 0.45)";
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      loadedOverlay.trail.forEach((pt: any, idx: number) => {
        const [px, py] = toPx(pt.x, pt.y);
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Obstacle layer from LiDAR ONLY if range sensor enabled
    if (snapshot.map_layers.obstacle_enabled && snapshot.map_layers.lidar_ranges.length > 0) {
      ctx.fillStyle = "#fb923c";
      for (const pt of snapshot.map_layers.lidar_ranges) {
        if (pt.range_m >= 5.9) continue;
        const [px, py] = toPx(pt.x, pt.y);
        ctx.beginPath();
        ctx.arc(px, py, 2.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // Robot trail
    if (snapshot.trail.length > 1) {
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2;
      ctx.beginPath();
      snapshot.trail.forEach((p, i) => {
        const [px, py] = toPx(p.x, p.y);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
    }

    // Candidates with uncertainty circle
    const stateColors: Record<string, string> = {
      NO_EVIDENCE: "#64748b",
      POSSIBLE_HUMAN: "#f59e0b",
      POTENTIAL_SURVIVOR_HIGH: "#f97316",
      OPERATOR_CONFIRMED: "#22c55e",
      OPERATOR_REJECTED: "#ef4444",
    };

    snapshot.candidates.forEach((c: Candidate) => {
      const [cx, cy] = toPx(c.x, c.y);
      const color = stateColors[c.state] || "#f59e0b";
      const rPx = Math.max(8, c.uncertainty_m * scale);

      // Uncertainty circle
      ctx.strokeStyle = color;
      ctx.fillStyle = `${color}22`;
      ctx.lineWidth = c.id === selectedCandidateId ? 2.5 : 1.2;
      ctx.beginPath();
      ctx.arc(cx, cy, rPx, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      // Center marker
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(cx, cy, 5, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = "#f8fafc";
      ctx.font = "bold 11px monospace";
      ctx.fillText(`${c.id} (${Math.round(c.confidence * 100)}%)`, cx + 8, cy - 6);
    });

    // Robot Pose & Heading Arrow
    const [rx, ry] = toPx(snapshot.pose.x, snapshot.pose.y);
    ctx.save();
    ctx.translate(rx, ry);
    ctx.rotate(-snapshot.pose.yaw); // canvas y is inverted
    ctx.fillStyle = "#22d3ee";
    ctx.strokeStyle = "#083344";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(13, 0);
    ctx.lineTo(-9, -8);
    ctx.lineTo(-5, 0);
    ctx.lineTo(-9, 8);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }, [snapshot, selectedCandidateId, loadedOverlay]);

  const handleCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!snapshot || !canvasRef.current) return;
    const rect = canvasRef.current.getBoundingClientRect();
    const clickX = ((e.clientX - rect.left) / rect.width) * canvasRef.current.width;
    const clickY = ((e.clientY - rect.top) / rect.height) * canvasRef.current.height;
    const arena = snapshot.map_layers.arena_layout;
    const worldW = arena ? arena.width_m : 14;
    const worldH = arena ? arena.height_m : 12;
    const pad = 26;
    const scale = Math.min((canvasRef.current.width - pad * 2) / worldW, (canvasRef.current.height - pad * 2) / worldH);

    for (const c of snapshot.candidates) {
      const cx = pad + c.x * scale;
      const cy = canvasRef.current.height - pad - c.y * scale;
      if (Math.hypot(clickX - cx, clickY - cy) <= 22) {
        onSelectCandidate(c.id);
        break;
      }
    }
  };

  const handleSaveMap = async () => {
    try {
      await api.saveMap(mapName || "sector-map");
      setSaveMsg("Saved");
      refreshMaps();
      setTimeout(() => setSaveMsg(null), 2000);
    } catch {
      setSaveMsg("Error");
    }
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <MapPin className="w-4 h-4 text-sky-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">Live Map</h2>
          <span className="text-[11px] font-mono text-slate-400">
            Pose: {snapshot ? `(${snapshot.pose.x.toFixed(2)}m, ${snapshot.pose.y.toFixed(2)}m) src=${snapshot.pose.source}` : "Not connected"}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {snapshot?.map_layers.obstacle_enabled && (
            <span className="px-2 py-0.5 rounded bg-orange-950/60 text-orange-300 border border-orange-700/50 font-mono">
              LiDAR Obstacles ON
            </span>
          )}
          {snapshot?.map_layers.slam_enabled && (
            <span className="px-2 py-0.5 rounded bg-sky-950/60 text-sky-300 border border-sky-700/50 font-mono">
              SLAM Grid ON
            </span>
          )}
        </div>
      </div>

      <canvas
        ref={canvasRef}
        width={620}
        height={400}
        onClick={handleCanvasClick}
        className="w-full h-[290px] sm:h-[330px] bg-slate-950 rounded-lg border border-slate-800 cursor-crosshair"
      />

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={mapName}
            onChange={(e) => setMapName(e.target.value)}
            placeholder="Map name"
            className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-xs text-slate-200 w-36"
          />
          <button
            onClick={handleSaveMap}
            className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 font-semibold flex items-center gap-1.5 min-h-[36px]"
          >
            <Save className="w-3.5 h-3.5" />
            Save Map
          </button>
          {saveMsg && <span className="text-emerald-400 font-mono">{saveMsg}</span>}
        </div>

        <div className="flex items-center gap-1.5">
          <FolderOpen className="w-3.5 h-3.5 text-slate-400" />
          <select
            className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200"
            onChange={(e) => {
              const found = savedMaps.find((m) => m.id === e.target.value);
              setLoadedOverlay(found ? found.data : null);
            }}
            defaultValue=""
          >
            <option value="">Overlay saved map: None</option>
            {savedMaps.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name} ({m.id})
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
};
