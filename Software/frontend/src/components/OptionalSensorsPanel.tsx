import React from "react";
import { Radio, Volume2 } from "lucide-react";
import { api } from "../api";
import { OptionalSensorPanel } from "../types";

interface OptionalSensorsPanelProps {
  panels: OptionalSensorPanel[];
  pauseToListenActive: boolean;
}

export const OptionalSensorsPanel: React.FC<OptionalSensorsPanelProps> = ({
  panels,
  pauseToListenActive,
}) => {
  if (panels.length === 0) {
    return null;
  }

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-2.5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Radio className="w-4 h-4 text-purple-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">
            Enabled Optional Sensors
          </h2>
        </div>
        <span className="text-[11px] font-mono text-slate-400">
          Configured via hardware.yaml
        </span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
        {panels.map((p) => (
          <div key={p.key} className="bg-slate-950 border border-slate-800 rounded-lg p-2.5 text-xs space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-slate-100">{p.title}</span>
              <div className="flex items-center gap-1.5 font-mono text-[10px]">
                <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                  {p.status}
                </span>
                <span
                  className={`px-1.5 py-0.5 rounded border ${
                    p.health === "OK"
                      ? "bg-emerald-950/60 text-emerald-300 border-emerald-700"
                      : "bg-amber-950/60 text-amber-300 border-amber-700"
                  }`}
                >
                  {p.health}
                </span>
              </div>
            </div>
            <div className="text-[11px] text-amber-300/90 font-medium">{p.disclaimer}</div>
            <div className="font-mono text-[11px] text-slate-400 break-words">
              {String(p.data?.note || (p.data?.min_front_m != null ? `Min front range: ${p.data.min_front_m} m` : "Active"))}
            </div>
            {p.key === "acoustic" && (
              <button
                onClick={() => api.pauseToListen().catch(() => {})}
                className={`mt-1 w-full min-h-[38px] rounded font-bold text-xs flex items-center justify-center gap-1.5 ${
                  pauseToListenActive
                    ? "bg-purple-600 text-white animate-pulse"
                    : "bg-slate-800 hover:bg-slate-700 text-purple-300 border border-purple-700/50"
                }`}
              >
                <Volume2 className="w-3.5 h-3.5" />
                {pauseToListenActive ? "Listening (Motors Paused)..." : "Pause to Listen (3s)"}
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
