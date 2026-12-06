import React, { useEffect, useState } from "react";
import { Save, Settings } from "lucide-react";
import { api } from "../api";

export const SettingsPage: React.FC = () => {
  const [settings, setSettings] = useState<any>(null);
  const [hardware, setHardware] = useState<any>(null);
  const [rawYaml, setRawYaml] = useState("");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const load = async () => {
    const cfg = (await api.getConfig()) as any;
    setSettings(cfg.settings);
    setHardware(cfg.hardware);
    setRawYaml(cfg.hardware_raw_yaml);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const saveAllSettings = async () => {
    setStatusMsg(null);
    setErrMsg(null);
    try {
      const res = (await api.saveSettings(settings)) as any;
      setSettings(res.settings);
      setStatusMsg("Settings saved & applied.");
    } catch (e: any) {
      setErrMsg(e.message || "Failed to save settings");
    }
  };

  const saveYaml = async () => {
    setStatusMsg(null);
    setErrMsg(null);
    try {
      const res = (await api.saveHardwareYaml(rawYaml)) as any;
      setHardware(res.hardware);
      setStatusMsg("hardware.yaml validated, saved & reloaded.");
    } catch (e: any) {
      setErrMsg(e.message || "Invalid hardware.yaml");
    }
  };

  if (!settings || !hardware) {
    return <div className="p-4 font-mono text-sm text-slate-400">Loading configuration...</div>;
  }

  return (
    <div className="space-y-4">
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Settings className="w-5 h-5 text-sky-400" />
          <h1 className="text-base font-bold text-slate-100">Settings & Hardware Configuration</h1>
        </div>
        {statusMsg && <span className="text-xs font-mono text-emerald-400">{statusMsg}</span>}
        {errMsg && <span className="text-xs font-mono text-red-400">{errMsg}</span>}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Runtime Settings */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-4 text-xs">
          <div className="flex items-center justify-between">
            <h2 className="font-bold text-sm uppercase text-slate-200">Runtime, Detection & Fusion</h2>
            <button
              onClick={saveAllSettings}
              className="px-3.5 py-2 rounded-lg bg-sky-700 hover:bg-sky-600 text-white font-bold flex items-center gap-1.5"
            >
              <Save className="w-4 h-4" /> Save Settings
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-slate-400 block">Deployment Mode</span>
              <select
                value={settings.deployment.mode}
                onChange={(e) =>
                  setSettings({ ...settings, deployment: { ...settings.deployment, mode: e.target.value } })
                }
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2"
              >
                <option value="all_in_one">Mode A: All-in-One (Raspberry Pi)</option>
                <option value="split">Mode B: Split (Pi Agent + Laptop Base)</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-slate-400 block">Detection Location</span>
              <select
                value={settings.detection.location}
                onChange={(e) =>
                  setSettings({ ...settings, detection: { ...settings.detection, location: e.target.value } })
                }
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2"
              >
                <option value="base_station">Base Station (Laptop)</option>
                <option value="onboard">Onboard (Raspberry Pi)</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-slate-400 block">Detector Max FPS</span>
              <input
                type="number"
                value={settings.detection.max_fps}
                onChange={(e) =>
                  setSettings({ ...settings, detection: { ...settings.detection, max_fps: Number(e.target.value) } })
                }
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2 font-mono"
              />
            </label>

            <label className="space-y-1">
              <span className="text-slate-400 block">Detector Threshold (0-1)</span>
              <input
                type="number"
                step="0.05"
                value={settings.detection.confidence_threshold}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    detection: { ...settings.detection, confidence_threshold: Number(e.target.value) },
                  })
                }
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2 font-mono"
              />
            </label>

            <label className="space-y-1 sm:col-span-2">
              <span className="text-slate-400 block">ONNX Nano Model Path (optional local .onnx)</span>
              <input
                type="text"
                value={settings.detection.onnx_model_path || ""}
                onChange={(e) =>
                  setSettings({ ...settings, detection: { ...settings.detection, onnx_model_path: e.target.value } })
                }
                placeholder="e.g. models/yolov8n_person.onnx"
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2 font-mono"
              />
            </label>

            <label className="space-y-1">
              <span className="text-slate-400 block">Fusion Mode</span>
              <select
                value={settings.fusion.mode}
                onChange={(e) => setSettings({ ...settings, fusion: { ...settings.fusion, mode: e.target.value } })}
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2"
              >
                <option value="weighted">Transparent Weighted Sum (Default)</option>
                <option value="log_odds">Log-Odds Option</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-slate-400 block">Heartbeat Timeout (ms)</span>
              <input
                type="number"
                value={settings.safety.heartbeat_timeout_ms}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    safety: { ...settings.safety, heartbeat_timeout_ms: Number(e.target.value) },
                  })
                }
                className="w-full bg-slate-950 border border-slate-700 rounded px-2.5 py-2 font-mono"
              />
            </label>
          </div>

          {/* Fusion Weights */}
          <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-bold text-slate-200">Fusion Weights</span>
              <span className="text-amber-400 font-mono text-[11px]">Illustrative, not validated</span>
            </div>
            <div className="grid grid-cols-5 gap-2">
              {Object.entries(settings.fusion.weights).map(([k, v]) => (
                <label key={k} className="space-y-1">
                  <span className="text-slate-400 uppercase block text-[10px]">{k}</span>
                  <input
                    type="number"
                    step="0.01"
                    value={Number(v)}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        fusion: {
                          ...settings.fusion,
                          weights: { ...settings.fusion.weights, [k]: Number(e.target.value) },
                        },
                      })
                    }
                    className="w-full bg-slate-900 border border-slate-700 rounded px-2 py-1 font-mono"
                  />
                </label>
              ))}
            </div>
          </div>

          {/* Component Status Overview */}
          <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2">
            <div className="font-bold text-slate-200">Configured Sensor Status (from hardware.yaml)</div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 font-mono text-[11px]">
              {Object.entries(hardware.sensors || {}).map(([k, v]: [string, any]) => (
                <div key={k} className="flex items-center justify-between bg-slate-900 px-2 py-1.5 rounded border border-slate-800">
                  <span>{v.name || k}</span>
                  <span className="text-slate-400">
                    {v.enabled ? "ON" : "OFF"} • {v.status}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* hardware.yaml Raw Editor */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex flex-col gap-3">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="font-bold text-sm uppercase text-slate-200">hardware.yaml Editor</h2>
              <p className="text-xs text-slate-400">
                Statuses: Selected | Provisional | Experimental | TBD. Toggle enabled: true/false to show/hide sensor panels.
              </p>
            </div>
            <button
              onClick={saveYaml}
              className="px-3.5 py-2 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white font-bold text-xs flex items-center gap-1.5"
            >
              <Save className="w-4 h-4" /> Validate & Save YAML
            </button>
          </div>
          <textarea
            value={rawYaml}
            onChange={(e) => setRawYaml(e.target.value)}
            rows={24}
            spellCheck={false}
            className="w-full flex-1 bg-slate-950 border border-slate-700 rounded-lg p-3 font-mono text-xs text-slate-200 leading-relaxed"
          />
        </div>
      </div>
    </div>
  );
};
