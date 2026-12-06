import React from "react";
import { NavLink } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  ClipboardCheck,
  History,
  OctagonAlert,
  Radio,
  Settings,
  ShieldAlert,
} from "lucide-react";
import { api } from "../api";
import { ConsoleSnapshot } from "../types";

interface LayoutProps {
  snapshot: ConsoleSnapshot | null;
  wsConnected: boolean;
  children: React.ReactNode;
}

export const Layout: React.FC<LayoutProps> = ({ snapshot, wsConnected, children }) => {
  const simulated = snapshot?.simulated ?? false;
  const linkLoss = snapshot?.safety?.link_loss_banner ?? false;
  const lowBatt = snapshot?.safety?.low_battery_prompt ?? false;
  const mission = snapshot?.mission;

  const navLinkClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-2 px-4 py-2.5 rounded-lg text-sm font-semibold transition min-h-[44px] ${
      isActive
        ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
        : "text-slate-300 hover:bg-slate-800 border border-transparent"
    }`;

  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      {/* Permanent Simulated Data Banner */}
      {simulated && (
        <div className="bg-amber-600 text-slate-950 font-bold text-center py-1.5 px-4 text-xs sm:text-sm tracking-wider uppercase flex items-center justify-center gap-2 no-print">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          SIMULATED DATA - All telemetry, camera feeds, sensor cues, and log records are flagged simulated=true
        </div>
      )}

      {/* Link Loss Red Banner */}
      {linkLoss && (
        <div className="bg-red-700 text-white font-bold text-center py-2 px-4 text-sm tracking-wide flex items-center justify-center gap-2 animate-pulse no-print">
          <ShieldAlert className="w-5 h-5 shrink-0" />
          LINK LOST - SAFE STOP COMMANDED (NO AUTOMATIC RETURN-TO-BASE)
        </div>
      )}

      {/* Low Battery Safe-State Prompt */}
      {lowBatt && (
        <div className="bg-rose-900/90 border-b border-rose-500 text-rose-100 text-center py-1.5 px-4 text-xs sm:text-sm font-semibold flex items-center justify-center gap-2 no-print">
          <AlertTriangle className="w-4 h-4 shrink-0 text-amber-300" />
          LOW BATTERY SAFE-STATE PROMPT - Bring rover to safe stop manually; no automatic return-to-base
        </div>
      )}

      {/* Top Header */}
      <header className="bg-slate-900/90 border-b border-slate-800 px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 no-print">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            <Radio className="w-6 h-6 text-sky-400" />
            <div>
              <div className="font-bold tracking-wide text-slate-100 leading-tight">SENTINEL-SAR</div>
              <div className="text-[11px] text-slate-400 font-mono">
                Responder Console • Mode: {snapshot?.deployment?.mode || "all_in_one"}
              </div>
            </div>
          </div>

          <span
            className={`ml-2 px-2.5 py-1 rounded text-xs font-mono font-semibold border ${
              wsConnected
                ? "bg-emerald-950/60 text-emerald-300 border-emerald-700/60"
                : "bg-red-950/60 text-red-300 border-red-700/60"
            }`}
          >
            {wsConnected ? "WS LIVE" : "WS RECONNECTING"}
          </span>

          {mission && (
            <span className="px-2.5 py-1 rounded text-xs font-mono bg-sky-950/70 text-sky-300 border border-sky-700/60">
              MISSION ACTIVE: {mission.name}
            </span>
          )}
        </div>

        <nav className="flex flex-wrap items-center gap-1.5">
          <NavLink to="/" end className={navLinkClass}>
            <Activity className="w-4 h-4" />
            Live Console
          </NavLink>
          <NavLink to="/missions" className={navLinkClass}>
            <History className="w-4 h-4" />
            Missions & Replay
          </NavLink>
          <NavLink to="/test-bench" className={navLinkClass}>
            <ClipboardCheck className="w-4 h-4" />
            Test Bench
          </NavLink>
          <NavLink to="/settings" className={navLinkClass}>
            <Settings className="w-4 h-4" />
            Settings & Hardware
          </NavLink>
        </nav>

        <button
          onClick={() => api.softwareStop().catch(() => {})}
          className="px-4 py-2.5 rounded-lg bg-red-600 hover:bg-red-500 active:bg-red-700 text-white font-bold text-xs sm:text-sm flex items-center gap-2 shadow-lg shadow-red-950/50 border border-red-400/50 min-h-[44px]"
          title="Software convenience stop only. Hardware latching e-stop & FlySky RC override are independent."
        >
          <OctagonAlert className="w-4 h-4" />
          Software stop (not the emergency stop)
        </button>
      </header>

      {/* Main Content */}
      <main className="flex-1 p-3 sm:p-4 max-w-[1800px] w-full mx-auto">{children}</main>

      {/* Mandatory Footer on every page */}
      <footer className="bg-slate-900 border-t border-slate-800 py-2.5 px-4 text-center text-xs text-slate-400 font-mono">
        Prototype - concept stage - decision support only
      </footer>
    </div>
  );
};
