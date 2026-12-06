import { ControlMode } from "./types";

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const j = JSON.parse(text);
      if (j.detail) msg = j.detail;
    } catch {
      // ignore
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getState: () => reqJson("/api/state"),
  controlLock: (client_id: string, action: "acquire" | "release", force = false) =>
    reqJson("/api/control/lock", { method: "POST", body: JSON.stringify({ client_id, action, force }) }),
  drive: (client_id: string, linear: number, angular: number, deadman_held: boolean) =>
    reqJson("/api/control/drive", { method: "POST", body: JSON.stringify({ client_id, linear, angular, deadman_held }) }),
  softwareStop: () => reqJson("/api/control/software-stop", { method: "POST" }),
  clearLadder: () => reqJson("/api/control/clear-ladder", { method: "POST" }),
  setMode: (mode: ControlMode) => reqJson("/api/control/mode", { method: "POST", body: JSON.stringify({ mode }) }),
  manualOverride: () => reqJson("/api/control/manual-override", { method: "POST" }),
  setAutonomyLevel: (level: number) =>
    reqJson("/api/control/autonomy-level", { method: "POST", body: JSON.stringify({ level }) }),
  pauseToListen: () => reqJson("/api/sensors/pause-to-listen", { method: "POST" }),
  candidateAction: (id: string, action: "confirm" | "reject" | "inspect", note: string) =>
    reqJson(`/api/candidates/${id}/action`, { method: "POST", body: JSON.stringify({ action, note, operator: "operator" }) }),
  injectFault: (fault_type: string, active: boolean, target_sensor?: string) =>
    reqJson("/api/simulator/fault", { method: "POST", body: JSON.stringify({ fault_type, active, target_sensor }) }),
  listMissions: () => reqJson("/api/missions"),
  startMission: (name: string, run_category: string, notes: string) =>
    reqJson("/api/missions/start", { method: "POST", body: JSON.stringify({ name, run_category, notes }) }),
  stopMission: () => reqJson("/api/missions/stop", { method: "POST" }),
  replayMission: (id: string) => reqJson(`/api/missions/${id}/replay`),
  listMaps: () => reqJson("/api/maps"),
  saveMap: (name: string) => reqJson("/api/maps/save", { method: "POST", body: JSON.stringify({ name }) }),
  getTestBench: (params?: { baseline_id?: string; assisted_id?: string }) => {
    const q = new URLSearchParams();
    if (params?.baseline_id) q.set("baseline_id", params.baseline_id);
    if (params?.assisted_id) q.set("assisted_id", params.assisted_id);
    const qs = q.toString();
    return reqJson(`/api/test-bench${qs ? `?${qs}` : ""}`);
  },
  updateTestBenchRow: (rowId: string, body: Record<string, unknown>) =>
    reqJson(`/api/test-bench/${rowId}`, { method: "PATCH", body: JSON.stringify(body) }),
  addLocalisationCheck: (body: { true_x: number; true_y: number; candidate_id?: string }) =>
    reqJson("/api/test-bench/localisation-check", { method: "POST", body: JSON.stringify(body) }),
  getConfig: () => reqJson("/api/config"),
  saveSettings: (settings: Record<string, unknown>) =>
    reqJson("/api/config/settings", { method: "PUT", body: JSON.stringify(settings) }),
  saveHardwareYaml: (raw_yaml: string) =>
    reqJson("/api/config/hardware", { method: "PUT", body: JSON.stringify({ raw_yaml }) }),
};
