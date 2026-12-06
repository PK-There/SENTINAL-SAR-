import React, { useEffect, useMemo, useRef, useState } from "react";
import { Gamepad2, Hand, Lock, ShieldAlert, Unlock } from "lucide-react";
import { api } from "../api";
import { ConsoleSnapshot, ControlMode } from "../types";

interface ControlPanelProps {
  snapshot: ConsoleSnapshot | null;
  sendDriveWs: (clientId: string, linear: number, angular: number, deadmanHeld: boolean) => void;
}

export const ControlPanel: React.FC<ControlPanelProps> = ({ snapshot, sendDriveWs }) => {
  const clientId = useMemo(() => {
    const existing = sessionStorage.getItem("sentinel_client_id");
    if (existing) return existing;
    const created = `op-${Math.random().toString(36).slice(2, 8)}`;
    sessionStorage.setItem("sentinel_client_id", created);
    return created;
  }, []);

  const [speedCap, setSpeedCap] = useState(60);
  const [joy, setJoy] = useState<{ x: number; y: number; active: boolean }>({ x: 0, y: 0, active: false });
  const [keysDown, setKeysDown] = useState<Set<string>>(new Set());
  const [modeError, setModeError] = useState<string | null>(null);
  const padRef = useRef<HTMLDivElement | null>(null);

  const lockHolder = snapshot?.safety?.lock_holder_id ?? null;
  const hasLock = lockHolder === clientId;
  const autonomyEnabled = snapshot?.safety?.autonomy_enabled ?? true;
  const currentMode = snapshot?.safety?.mode ?? "TELEOPERATION";
  const isAutonomous = currentMode === "SUPERVISED_AUTONOMY";
  const serverAutoLevel = snapshot?.safety?.autonomy_level ?? 60;
  const autoStatus = snapshot?.safety?.autonomy_status ?? "Standby (Manual mode)";
  const [autoLevel, setAutoLevel] = useState<number>(serverAutoLevel);

  useEffect(() => {
    setAutoLevel(serverAutoLevel);
  }, [serverAutoLevel]);

  // Keyboard deadman listeners
  useEffect(() => {
    const isTypingTarget = (el: EventTarget | null) =>
      el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement;

    const onKeyDown = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target)) return;
      const k = e.key.toLowerCase();
      if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
        e.preventDefault();
        setKeysDown((prev) => {
          const next = new Set(prev);
          next.add(k);
          return next;
        });
      }
    };

    const onKeyUp = (e: KeyboardEvent) => {
      const k = e.key.toLowerCase();
      setKeysDown((prev) => {
        if (!prev.has(k)) return prev;
        const next = new Set(prev);
        next.delete(k);
        return next;
      });
    };

    const onBlur = () => {
      setKeysDown(new Set());
      setJoy({ x: 0, y: 0, active: false });
      if (hasLock) sendDriveWs(clientId, 0, 0, false);
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [clientId, hasLock, sendDriveWs]);

  // Continuous 10 Hz deadman drive transmitter while held, immediate zero on release
  useEffect(() => {
    if (!hasLock) return;
    let lin = 0;
    let ang = 0;
    let held = false;

    if (joy.active) {
      lin = -joy.y;
      ang = -joy.x;
      held = true;
    } else if (keysDown.size > 0) {
      if (keysDown.has("w") || keysDown.has("arrowup")) lin += 1;
      if (keysDown.has("s") || keysDown.has("arrowdown")) lin -= 1;
      if (keysDown.has("a") || keysDown.has("arrowleft")) ang += 1;
      if (keysDown.has("d") || keysDown.has("arrowright")) ang -= 1;
      held = true;
    }

    const scale = speedCap / 100;
    const effLin = Number((lin * scale).toFixed(3));
    const effAng = Number((ang * scale).toFixed(3));

    sendDriveWs(clientId, effLin, effAng, held);
    if (!held) return;

    const timer = window.setInterval(() => {
      sendDriveWs(clientId, effLin, effAng, true);
    }, 100);
    return () => window.clearInterval(timer);
  }, [joy, keysDown, speedCap, hasLock, clientId, sendDriveWs]);

  const updateJoystickFromPointer = (clientX: number, clientY: number) => {
    if (!padRef.current) return;
    const rect = padRef.current.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const maxR = rect.width / 2 - 18;
    let dx = (clientX - cx) / maxR;
    let dy = (clientY - cy) / maxR;
    const mag = Math.hypot(dx, dy);
    if (mag > 1) {
      dx /= mag;
      dy /= mag;
    }
    setJoy({ x: dx, y: dy, active: true });
  };

  const releaseJoystick = () => {
    setJoy({ x: 0, y: 0, active: false });
    if (hasLock) sendDriveWs(clientId, 0, 0, false);
  };

  const handleModeClick = async (mode: ControlMode) => {
    setModeError(null);
    try {
      await api.setMode(mode);
    } catch (e: any) {
      setModeError(e.message || "Mode rejected");
    }
  };

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gamepad2 className="w-4 h-4 text-sky-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">
            Drive Control (Deadman)
          </h2>
        </div>

        {/* Single-Controller Lock */}
        <div className="flex items-center gap-2 text-xs font-mono">
          <span className="text-slate-400">
            Lock: {lockHolder ? (hasLock ? "YOU" : lockHolder) : "Unlocked"}
          </span>
          {hasLock ? (
            <button
              onClick={() => api.controlLock(clientId, "release").catch(() => {})}
              className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 flex items-center gap-1 min-h-[36px]"
            >
              <Unlock className="w-3.5 h-3.5" /> Release
            </button>
          ) : (
            <button
              onClick={() => api.controlLock(clientId, "acquire", lockHolder !== null).catch(() => {})}
              className="px-3 py-1.5 rounded bg-sky-700 hover:bg-sky-600 text-white font-semibold flex items-center gap-1 min-h-[36px]"
            >
              <Lock className="w-3.5 h-3.5" /> {lockHolder ? "Take Lock" : "Acquire Lock"}
            </button>
          )}
        </div>
      </div>

      {/* Manual <-> Autonomous Shifter + Mode Selector + Autonomy Level */}
      <div className="space-y-2 bg-slate-950 border border-slate-800 rounded-lg p-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold text-slate-300">Drive Shifter</span>
          <div className="inline-flex rounded-lg border border-slate-700 overflow-hidden text-xs font-mono font-bold">
            <button
              onClick={() => handleModeClick("TELEOPERATION")}
              className={`px-3 py-1.5 transition ${
                !isAutonomous
                  ? "bg-sky-600 text-white"
                  : "bg-slate-900 text-slate-400 hover:text-slate-200"
              }`}
            >
              MANUAL
            </button>
            <button
              disabled={!autonomyEnabled}
              onClick={() => handleModeClick("SUPERVISED_AUTONOMY")}
              className={`px-3 py-1.5 transition ${
                isAutonomous
                  ? "bg-emerald-600 text-white"
                  : !autonomyEnabled
                  ? "bg-slate-900 text-slate-600 cursor-not-allowed"
                  : "bg-slate-900 text-slate-400 hover:text-slate-200"
              }`}
            >
              AUTONOMOUS
            </button>
          </div>
        </div>

        <div className="space-y-1">
          <div className="flex justify-between text-[11px] font-mono">
            <span className="text-slate-400">Autonomy Level</span>
            <span className="text-emerald-300 font-bold">{autoLevel}%</span>
          </div>
          <input
            type="range"
            min={0}
            max={100}
            step={5}
            value={autoLevel}
            onChange={(e) => {
              const v = Number(e.target.value);
              setAutoLevel(v);
              api.setAutonomyLevel(v).catch(() => {});
            }}
            className="w-full accent-emerald-500 h-2"
          />
          <div className="text-[11px] font-mono text-slate-400 truncate" title={autoStatus}>
            Autonomy: <span className={isAutonomous ? "text-emerald-300" : "text-slate-300"}>{autoStatus}</span>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-1.5 pt-1">
          {(["TELEOPERATION", "ASSISTED", "SUPERVISED_AUTONOMY"] as ControlMode[]).map((m) => {
            const active = currentMode === m;
            const disabled = m === "SUPERVISED_AUTONOMY" && !autonomyEnabled;
            return (
              <button
                key={m}
                disabled={disabled}
                onClick={() => handleModeClick(m)}
                title={
                  disabled
                    ? "Disabled until Test Bench prerequisites pass"
                    : `Switch mode to ${m}`
                }
                className={`py-2 px-2 rounded-lg text-[11px] font-mono font-bold border min-h-[44px] transition ${
                  active
                    ? "bg-sky-600 border-sky-400 text-white"
                    : disabled
                    ? "bg-slate-950 border-slate-800 text-slate-600 cursor-not-allowed"
                    : "bg-slate-950 border-slate-700 text-slate-300 hover:border-slate-500"
                }`}
              >
                {m.replace("_", " ")}
              </button>
            );
          })}
        </div>
        {modeError && <div className="text-xs text-red-400 font-mono">{modeError}</div>}
      </div>

      {/* Joystick & Speed Limiter */}
      <div className="flex flex-wrap items-center gap-4 justify-around bg-slate-950 border border-slate-800 rounded-lg p-3">
        <div
          ref={padRef}
          onPointerDown={(e) => {
            if (!hasLock) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            updateJoystickFromPointer(e.clientX, e.clientY);
          }}
          onPointerMove={(e) => {
            if (joy.active && hasLock) updateJoystickFromPointer(e.clientX, e.clientY);
          }}
          onPointerUp={releaseJoystick}
          onPointerCancel={releaseJoystick}
          className={`relative w-36 h-36 rounded-full border-2 touch-none select-none flex items-center justify-center ${
            hasLock
              ? "border-sky-500/60 bg-slate-900 cursor-grab active:cursor-grabbing"
              : "border-slate-800 bg-slate-950 opacity-50 cursor-not-allowed"
          }`}
        >
          <div className="absolute inset-4 rounded-full border border-dashed border-slate-700 pointer-events-none" />
          <div
            className="w-12 h-12 rounded-full bg-sky-500/80 border-2 border-sky-200 shadow-lg pointer-events-none"
            style={{
              transform: `translate(${joy.x * 42}px, ${joy.y * 42}px)`,
            }}
          />
        </div>

        <div className="flex-1 min-w-[180px] space-y-3">
          <div>
            <div className="flex justify-between text-xs font-mono mb-1">
              <span className="text-slate-400">Speed Limit</span>
              <span className="text-sky-300 font-bold">{speedCap}%</span>
            </div>
            <input
              type="range"
              min={10}
              max={100}
              step={5}
              value={speedCap}
              onChange={(e) => setSpeedCap(Number(e.target.value))}
              className="w-full accent-sky-500 h-2"
            />
          </div>

          <div className="text-[11px] font-mono text-slate-400">
            Keyboard: Hold <span className="text-slate-200">WASD</span> or{" "}
            <span className="text-slate-200">Arrows</span>. Release = zero command.
          </div>

          <div className="grid grid-cols-1 gap-2">
            <button
              onClick={() => api.manualOverride().catch(() => {})}
              className="min-h-[44px] rounded-lg bg-amber-600 hover:bg-amber-500 text-slate-950 font-bold text-xs flex items-center justify-center gap-1.5"
            >
              <Hand className="w-4 h-4" />
              Instant Manual Override
            </button>
            <button
              onClick={() => api.softwareStop().catch(() => {})}
              className="min-h-[44px] rounded-lg bg-red-700 hover:bg-red-600 text-white font-bold text-xs flex items-center justify-center gap-1.5"
            >
              <ShieldAlert className="w-4 h-4" />
              Software stop (not the emergency stop)
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
