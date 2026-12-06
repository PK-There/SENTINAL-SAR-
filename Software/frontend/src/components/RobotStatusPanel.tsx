import React from "react";
import { Battery, Cpu, Gauge, RotateCcw, ShieldCheck, Thermometer, Wifi, Wind } from "lucide-react";
import { api } from "../api";
import { ConsoleSnapshot, DegradedLevel, MQ2Reading, DHT11Reading, UltrasonicReading } from "../types";

interface RobotStatusPanelProps {
  snapshot: ConsoleSnapshot | null;
}

const LADDER: DegradedLevel[] = ["FULL", "REDUCED", "ASSISTED", "SAFE_STOP"];

// ── Ultrasonic arc visual helper ─────────────────────────────────────────────
const UltrasonicBar: React.FC<{ reading: UltrasonicReading; maxM?: number }> = ({ reading, maxM = 4.0 }) => {
  const d = reading.distance_m;
  const pct = d !== null ? Math.min(100, (d / maxM) * 100) : 0;
  const color =
    reading.health === "FAULT"
      ? "bg-red-500"
      : d === null
      ? "bg-slate-700"
      : d < 0.30
      ? "bg-red-500"
      : d < 0.60
      ? "bg-amber-400"
      : "bg-emerald-500";
  return (
    <div className="flex flex-col items-center gap-1 text-[10px] font-mono">
      <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
        <div className={`h-full rounded-full transition-all duration-200 ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <span className={`font-bold ${reading.health === "FAULT" ? "text-red-400" : d !== null && d < 0.30 ? "text-red-300" : "text-slate-300"}`}>
        {reading.health === "FAULT" ? "FAULT" : d !== null ? `${d.toFixed(2)} m` : "Not measured"}
      </span>
      <span className="text-slate-500">{reading.label}</span>
    </div>
  );
};

// ── MQ2 gauge ────────────────────────────────────────────────────────────────
const MQ2Badge: React.FC<{ mq2: MQ2Reading }> = ({ mq2 }) => {
  const stateColor =
    mq2.state === "ALARM" ? "text-red-300 border-red-600 bg-red-950/60"
    : mq2.state === "WARN" ? "text-amber-300 border-amber-600 bg-amber-950/60"
    : mq2.health === "FAULT" ? "text-red-400 border-red-700 bg-red-950/50"
    : mq2.health === "NOT_CONNECTED" ? "text-slate-500 border-slate-700 bg-slate-900"
    : "text-emerald-300 border-emerald-800 bg-emerald-950/40";
  return (
    <div className={`flex items-center justify-between px-2 py-1.5 rounded border ${stateColor}`}>
      <div className="flex items-center gap-1.5">
        <Wind className="w-3.5 h-3.5" />
        <span className="font-semibold text-[11px]">MQ2 Gas</span>
      </div>
      <div className="text-right font-mono text-[11px]">
        {mq2.health === "NOT_CONNECTED" ? (
          <span className="text-slate-500">Not connected</span>
        ) : mq2.health === "FAULT" ? (
          <span className="text-red-400">FAULT</span>
        ) : (
          <>
            <span className="font-bold">{mq2.state}</span>
            {mq2.raw !== null && <span className="ml-1 text-slate-400">({mq2.raw} ADC / {mq2.pct?.toFixed(0)}%)</span>}
          </>
        )}
      </div>
    </div>
  );
};

// ── DHT11 card ───────────────────────────────────────────────────────────────
const DHT11Card: React.FC<{ dht11: DHT11Reading }> = ({ dht11 }) => {
  const isOk = dht11.health === "OK";
  const isFault = dht11.health === "FAULT";
  return (
    <div className={`flex items-center justify-between px-2 py-1.5 rounded border ${
      isFault ? "border-red-700 bg-red-950/50" : isOk ? "border-slate-700 bg-slate-950" : "border-slate-800 bg-slate-900"
    }`}>
      <div className="flex items-center gap-1.5 text-slate-400">
        <Thermometer className="w-3.5 h-3.5" />
        <span className="font-semibold text-[11px]">DHT11</span>
      </div>
      <div className="font-mono text-[11px] text-right">
        {dht11.health === "NOT_CONNECTED" ? (
          <span className="text-slate-500">Not connected</span>
        ) : isFault ? (
          <span className="text-red-400">FAULT</span>
        ) : (
          <span className="text-slate-200">
            {dht11.temperature_c !== null ? `${dht11.temperature_c}°C` : "Not measured"}
            {" / "}
            {dht11.humidity_pct !== null ? `${dht11.humidity_pct}% RH` : "Not measured"}
          </span>
        )}
      </div>
    </div>
  );
};

export const RobotStatusPanel: React.FC<RobotStatusPanelProps> = ({ snapshot }) => {
  const tel = snapshot?.telemetry;
  const safety = snapshot?.safety;

  const fmtVal = (v: number | null | undefined, unit = "") =>
    v === null || v === undefined ? "Not measured" : `${v}${unit}`;

  const ultrasonics: UltrasonicReading[] = tel?.ultrasonics ?? [];
  const mq2: MQ2Reading = tel?.mq2 ?? { raw: null, pct: null, state: "NOT_CONNECTED", health: "NOT_CONNECTED", note: "" };
  const dht11: DHT11Reading = tel?.dht11 ?? { temperature_c: null, humidity_pct: null, health: "NOT_CONNECTED" };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Cpu className="w-4 h-4 text-emerald-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">Robot Status</h2>
        </div>
        <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
          Adapter: {snapshot?.adapter_type || "Not connected"}
        </span>
      </div>

      {/* Degraded Mode Ladder */}
      <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-2.5">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-slate-300 uppercase">Degraded-Mode Ladder</span>
          {safety && safety.degraded_level !== "FULL" && (
            <button
              onClick={() => api.clearLadder().catch((e) => alert(e.message))}
              className="px-2.5 py-1 rounded bg-amber-600 hover:bg-amber-500 text-slate-950 font-bold text-xs flex items-center gap-1"
            >
              <RotateCcw className="w-3 h-3" />
              Operator Clear Ladder
            </button>
          )}
        </div>
        <div className="grid grid-cols-4 gap-1.5">
          {LADDER.map((lvl) => {
            const active = safety?.degraded_level === lvl;
            const color =
              lvl === "FULL"
                ? "border-emerald-500 bg-emerald-950/60 text-emerald-300"
                : lvl === "REDUCED"
                ? "border-amber-500 bg-amber-950/60 text-amber-300"
                : lvl === "ASSISTED"
                ? "border-sky-500 bg-sky-950/60 text-sky-300"
                : "border-red-500 bg-red-950/70 text-red-200";
            return (
              <div
                key={lvl}
                className={`text-center py-1.5 px-1 rounded text-[11px] font-mono font-bold border ${
                  active ? color : "border-slate-800 bg-slate-900 text-slate-500"
                }`}
              >
                {lvl}
              </div>
            );
          })}
        </div>
        {safety?.active_reasons && safety.active_reasons.length > 0 && (
          <div className="mt-2 text-xs text-amber-300 font-mono space-y-0.5">
            {safety.active_reasons.map((r, i) => (
              <div key={i}>• {r}</div>
            ))}
          </div>
        )}
      </div>

      {/* Core Telemetry Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 flex items-center gap-1 mb-0.5">
            <Gauge className="w-3.5 h-3.5" /> Mode
          </div>
          <div className="font-mono font-bold text-sky-300">{tel?.mode || "Not connected"}</div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 flex items-center gap-1 mb-0.5">
            <Battery className="w-3.5 h-3.5" /> Battery
          </div>
          <div className="font-mono font-bold text-slate-100">
            {tel ? `${fmtVal(tel.battery_pct, "%")} / ${fmtVal(tel.battery_v, " V")}` : "Not measured"}
          </div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 flex items-center gap-1 mb-0.5">
            <Wifi className="w-3.5 h-3.5" /> Wi-Fi / RC
          </div>
          <div className="font-mono text-[11px] text-slate-200">
            {tel ? `${tel.link.wifi} | ${tel.link.rc}` : "Not connected"}
          </div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 mb-0.5">Heartbeat Age</div>
          <div className="font-mono font-bold text-slate-100">
            {fmtVal(tel?.heartbeat_age_ms, " ms")}
          </div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 mb-0.5">ESP32 State</div>
          <div className="font-mono font-bold text-slate-100">{tel?.esp32_state || "Not connected"}</div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 flex items-center gap-1 mb-0.5">
            <ShieldCheck className="w-3.5 h-3.5" /> Physical E-Stop
          </div>
          <div className="font-mono text-[11px] text-amber-300">
            {tel?.hardware_estop || "Hardware - not software-monitored"}
          </div>
        </div>
      </div>

      {/* ── Ultrasonic Proximity (3 sensors) ─────────────────────────────────── */}
      {(ultrasonics.length > 0 || true) && (
        <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-2.5">
          <div className="text-xs font-semibold text-slate-300 uppercase mb-2 flex items-center gap-1.5">
            <span>🔊</span> Ultrasonic Proximity
            <span className="text-slate-600 font-normal normal-case text-[10px]">— obstacle awareness only</span>
          </div>
          {ultrasonics.length === 0 ? (
            <div className="text-[11px] font-mono text-slate-500">Not connected — enable in hardware.yaml</div>
          ) : (
            <div className="grid grid-cols-3 gap-3">
              {ultrasonics.map((us) => (
                <UltrasonicBar key={us.id} reading={us} />
              ))}
            </div>
          )}
          <div className="mt-1.5 text-[10px] text-slate-600">
            ⚠ Red &lt;30 cm warning threshold (software only)
          </div>
        </div>
      )}

      {/* ── MQ2 + DHT11 row ────────────────────────────────────────────────── */}
      <div className="flex flex-col gap-1.5">
        <MQ2Badge mq2={mq2} />
        <DHT11Card dht11={dht11} />
      </div>

      {/* 6 Motors */}
      <div>
        <div className="text-xs font-semibold text-slate-400 uppercase mb-1">Motors (6WD)</div>
        <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5 text-[11px] font-mono">
          {(tel?.motors?.length ? tel.motors : Array.from({ length: 6 }, (_, index) => ({ index, rpm: null, current_a: null, fault: null }))).map(
            (m) => (
              <div
                key={m.index}
                className={`p-1.5 rounded border ${
                  m.fault ? "bg-red-950/60 border-red-600 text-red-200" : "bg-slate-950 border-slate-800 text-slate-300"
                }`}
              >
                <div className="font-bold">M{m.index + 1}</div>
                <div>{m.rpm === null ? "Not meas." : `${m.rpm} rpm`}</div>
                <div>{m.current_a === null ? "-" : `${m.current_a} A`}</div>
                {m.fault && <div className="text-red-300 font-bold truncate">{m.fault}</div>}
              </div>
            )
          )}
        </div>
      </div>

      {/* Sensor Health & Temperatures */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 font-semibold mb-1">Sensor Health</div>
          <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
            {tel && Object.keys(tel.sensor_health).length > 0 ? (
              Object.entries(tel.sensor_health).map(([k, v]) => (
                <span
                  key={k}
                  className={`px-2 py-0.5 rounded border ${
                    v === "OK"
                      ? "bg-emerald-950/50 text-emerald-300 border-emerald-800"
                      : "bg-red-950/60 text-red-300 border-red-700"
                  }`}
                >
                  {k}: {v}
                </span>
              ))
            ) : (
              <span className="text-slate-500">Not connected</span>
            )}
          </div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 font-semibold mb-1">Temperatures</div>
          <div className="flex flex-wrap gap-2 font-mono text-[11px] text-slate-300">
            {tel && Object.keys(tel.temps).length > 0 ? (
              Object.entries(tel.temps).map(([k, v]) => (
                <span key={k}>
                  {k}: {v === null ? "Not measured" : `${v}°C`}
                </span>
              ))
            ) : (
              <span className="text-slate-500">Not measured</span>
            )}
          </div>
        </div>
      </div>

      {/* MPU6050 IMU & NEO-6M GPS */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 font-semibold mb-1">MPU6050 IMU</div>
          <div className="font-mono text-[11px] text-slate-300">
            {tel?.imu && tel.imu.health === "OK" ? (
              <div className="space-y-0.5">
                <div>
                  Roll: {tel.imu.roll ?? "-"}° | Pitch: {tel.imu.pitch ?? "-"}° | Yaw: {tel.imu.yaw ?? "-"} rad
                </div>
                <div className="text-slate-400">
                  Accel: ({tel.imu.ax ?? "-"}, {tel.imu.ay ?? "-"}, {tel.imu.az ?? "-"}) m/s²
                </div>
              </div>
            ) : (
              <span className="text-slate-500">{tel?.imu?.health ?? "NOT_CONNECTED"}</span>
            )}
          </div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-2">
          <div className="text-slate-400 font-semibold mb-1">NEO-6M GPS</div>
          <div className="font-mono text-[11px] text-slate-300">
            {tel?.gps && tel.gps.fix ? (
              <div className="space-y-0.5">
                <div>
                  {tel.gps.lat?.toFixed(6)}, {tel.gps.lon?.toFixed(6)}
                </div>
                <div className="text-slate-400">
                  Alt: {tel.gps.alt_m ?? "-"}m | Sats: {tel.gps.satellites ?? 0}
                </div>
              </div>
            ) : (
              <span className="text-slate-500">
                {tel?.gps?.health ?? "NOT_CONNECTED"} ({tel?.gps?.satellites ?? 0} sats)
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
