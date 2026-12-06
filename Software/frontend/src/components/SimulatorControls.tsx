import React from "react";
import { Wrench } from "lucide-react";
import { api } from "../api";

interface SimulatorControlsProps {
  activeFaults: string[];
}

const FAULTS = [
  { key: "wifi_loss", label: "Wi-Fi Loss" },
  { key: "rc_loss", label: "RC Loss" },
  { key: "heartbeat_timeout", label: "Heartbeat Timeout" },
  { key: "sensor_dropout", label: "Camera Dropout" },
  { key: "motor_stall", label: "Motor Stall" },
  { key: "low_battery", label: "Low Battery" },
  { key: "false_sensor_signal", label: "False Sensor Signal" },
];

export const SimulatorControls: React.FC<SimulatorControlsProps> = ({ activeFaults }) => {
  return (
    <div className="bg-amber-950/20 border border-amber-700/50 rounded-xl p-3 flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Wrench className="w-4 h-4 text-amber-400" />
          <h2 className="font-bold text-xs tracking-wide uppercase text-amber-300">
            Simulator Fault Injection
          </h2>
        </div>
        <button
          onClick={() => api.injectFault("clear_all", false).catch(() => {})}
          className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-xs font-mono text-slate-200 border border-slate-600"
        >
          Clear All Faults
        </button>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {FAULTS.map((f) => {
          const isOn = activeFaults.includes(f.key);
          return (
            <button
              key={f.key}
              onClick={() =>
                api
                  .injectFault(f.key, !isOn, f.key === "sensor_dropout" ? "camera" : undefined)
                  .catch(() => {})
              }
              className={`px-3 py-2 rounded-lg text-xs font-mono font-semibold border min-h-[40px] transition ${
                isOn
                  ? "bg-red-700 border-red-400 text-white"
                  : "bg-slate-900 border-slate-700 text-slate-300 hover:border-amber-500"
              }`}
            >
              {isOn ? `ACTIVE: ${f.label}` : `Inject ${f.label}`}
            </button>
          );
        })}
      </div>
    </div>
  );
};
