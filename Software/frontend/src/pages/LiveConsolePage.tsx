import React, { useState } from "react";
import { Play, Square, Terminal } from "lucide-react";
import { api } from "../api";
import { CameraFeedsPanel } from "../components/CameraFeedsPanel";
import { CandidatePanel } from "../components/CandidatePanel";
import { ControlPanel } from "../components/ControlPanel";
import { LiveMapPanel } from "../components/LiveMapPanel";
import { OptionalSensorsPanel } from "../components/OptionalSensorsPanel";
import { RobotStatusPanel } from "../components/RobotStatusPanel";
import { SimulatorControls } from "../components/SimulatorControls";
import { ConsoleSnapshot } from "../types";

interface LiveConsolePageProps {
  snapshot: ConsoleSnapshot | null;
  sendDriveWs: (clientId: string, linear: number, angular: number, deadmanHeld: boolean) => void;
}

export const LiveConsolePage: React.FC<LiveConsolePageProps> = ({ snapshot, sendDriveWs }) => {
  const [selectedCandidateId, setSelectedCandidateId] = useState<string | null>(null);
  const [missionName, setMissionName] = useState("Sector-Alpha-Run");
  const [runCategory, setRunCategory] = useState<"standard" | "teleop_baseline" | "assisted_run">("standard");

  const activeMission = snapshot?.mission ?? null;

  const handleToggleMission = async () => {
    if (activeMission) {
      await api.stopMission().catch((e) => alert(e.message));
    } else {
      await api.startMission(missionName || "Mission", runCategory, "").catch((e) => alert(e.message));
    }
  };

  return (
    <div className="flex flex-col gap-3">
      {/* Quick Mission Bar */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-bold uppercase tracking-wide text-slate-300">Mission Log:</span>
          {!activeMission ? (
            <>
              <input
                type="text"
                value={missionName}
                onChange={(e) => setMissionName(e.target.value)}
                placeholder="Mission name"
                className="bg-slate-950 border border-slate-700 rounded px-2.5 py-1.5 text-xs text-slate-100 w-44"
              />
              <select
                value={runCategory}
                onChange={(e) => setRunCategory(e.target.value as any)}
                className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-xs text-slate-200"
              >
                <option value="standard">Standard Run</option>
                <option value="teleop_baseline">Teleop Baseline Run</option>
                <option value="assisted_run">Assisted Run</option>
              </select>
              <button
                onClick={handleToggleMission}
                className="px-3.5 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white font-bold text-xs flex items-center gap-1.5 min-h-[38px]"
              >
                <Play className="w-3.5 h-3.5" /> Start Mission
              </button>
            </>
          ) : (
            <div className="flex items-center gap-3">
              <span className="font-mono text-emerald-300 font-semibold">
                Recording: {activeMission.name} ({activeMission.run_category})
              </span>
              <button
                onClick={handleToggleMission}
                className="px-3.5 py-1.5 rounded-lg bg-rose-700 hover:bg-rose-600 text-white font-bold text-xs flex items-center gap-1.5 min-h-[38px]"
              >
                <Square className="w-3.5 h-3.5" /> Stop Mission
              </button>
            </div>
          )}
        </div>

        <div className="text-[11px] font-mono text-slate-400">
          Detection: {snapshot?.detector_stats.location || "base_station"} •{" "}
          {snapshot?.detector_stats.fps != null ? `${snapshot.detector_stats.fps} FPS` : "FPS: Not measured"}
        </div>
      </div>

      {/* Primary 4-Panel Grid */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        {/* Left Column: LIVE MAP + CONTROL */}
        <div className="xl:col-span-6 flex flex-col gap-3">
          <LiveMapPanel
            snapshot={snapshot}
            selectedCandidateId={selectedCandidateId}
            onSelectCandidate={setSelectedCandidateId}
          />
          <ControlPanel snapshot={snapshot} sendDriveWs={sendDriveWs} />
        </div>

        {/* Right Column: CAMERA FEEDS + ROBOT STATUS + SELECTED CANDIDATE */}
        <div className="xl:col-span-6 flex flex-col gap-3">
          <CameraFeedsPanel snapshot={snapshot} />
          <RobotStatusPanel snapshot={snapshot} />
          <CandidatePanel
            candidates={snapshot?.candidates || []}
            selectedId={selectedCandidateId}
            onSelect={setSelectedCandidateId}
          />
        </div>
      </div>

      {/* Optional Enabled Sensors (hidden unless enabled in hardware.yaml) */}
      <OptionalSensorsPanel
        panels={snapshot?.optional_sensors || []}
        pauseToListenActive={snapshot?.telemetry.pause_to_listen_active ?? false}
      />

      {/* Simulator Fault Injection */}
      {snapshot?.simulated && (
        <SimulatorControls activeFaults={snapshot.telemetry.active_faults || []} />
      )}

      {/* Live Append-Only Event Log Tail */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-3">
        <div className="flex items-center justify-between mb-2">
          <div className="flex items-center gap-2">
            <Terminal className="w-4 h-4 text-slate-400" />
            <h2 className="font-bold text-xs tracking-wide uppercase text-slate-300">
              Append-Only Event Log (Recent)
            </h2>
          </div>
          <span className="text-[11px] font-mono text-slate-500">
            Every action, mode change, fault & candidate transition
          </span>
        </div>
        <div className="max-h-40 overflow-y-auto bg-slate-950 border border-slate-800 rounded-lg p-2 font-mono text-[11px] space-y-1">
          {(snapshot?.recent_events || [])
            .slice()
            .reverse()
            .slice(0, 20)
            .map((ev, i) => (
              <div key={ev.id ?? i} className="flex flex-wrap gap-2 text-slate-300">
                <span className="text-slate-500">{new Date(ev.t * 1000).toLocaleTimeString()}</span>
                <span className="text-sky-400 font-semibold">[{ev.event_type}]</span>
                <span>{ev.message}</span>
                {ev.simulated && <span className="text-amber-400">(simulated=true)</span>}
              </div>
            ))}
        </div>
      </div>
    </div>
  );
};
