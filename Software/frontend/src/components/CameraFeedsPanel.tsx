import React from "react";
import { Camera, AlertCircle } from "lucide-react";
import { ConsoleSnapshot } from "../types";

interface CameraFeedsPanelProps {
  snapshot: ConsoleSnapshot | null;
}

export const CameraFeedsPanel: React.FC<CameraFeedsPanelProps> = ({ snapshot }) => {
  const feeds = snapshot?.feeds || [];
  const det = snapshot?.detector_stats;
  const boxes = snapshot?.detection_boxes || [];
  const boxesByCamera = snapshot?.detection_boxes_by_camera || {};

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Camera className="w-4 h-4 text-sky-400" />
          <h2 className="font-bold text-sm tracking-wide uppercase text-slate-200">Camera Feeds</h2>
        </div>
        <div className="text-[11px] font-mono text-slate-400">
          Detector ({det?.location || "base_station"} / {det?.backend || "TBD"}):{" "}
          {det?.fps != null ? `${det.fps} FPS` : "Not measured"} •{" "}
          {det?.latency_ms != null ? `${det.latency_ms} ms` : "Not measured"}
          {det?.model_loaded === false && det?.model_error ? (
            <span className="ml-2 text-amber-400">({det.model_error})</span>
          ) : null}
        </div>
      </div>

      {feeds.length === 0 ? (
        <div className="bg-slate-950 border border-slate-800 rounded-lg p-6 text-center text-slate-400 text-sm font-mono">
          No enabled cameras in hardware.yaml (Not connected)
        </div>
      ) : (
        <div className={`grid gap-2.5 ${feeds.length === 1 ? "grid-cols-1" : "grid-cols-1 md:grid-cols-2"}`}>
          {feeds.slice(0, 3).map((feed, idx) => (
            <div key={feed.id} className="bg-slate-950 border border-slate-800 rounded-lg overflow-hidden">
              <div className="px-2.5 py-1.5 bg-slate-900/90 border-b border-slate-800 flex items-center justify-between text-xs font-mono">
                <span className="font-semibold text-slate-200">
                  {feed.name} ({feed.source_type})
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-slate-400">
                    {feed.fps != null ? `${feed.fps} FPS` : "FPS: Not measured"} |{" "}
                    {feed.latency_ms != null ? `${feed.latency_ms} ms` : "Lat: Not measured"}
                  </span>
                  <span
                    className={`px-1.5 py-0.5 rounded font-bold ${
                      feed.status === "CONNECTED" && !feed.stale
                        ? "bg-emerald-950 text-emerald-300 border border-emerald-700"
                        : feed.stale || feed.status === "STALE"
                        ? "bg-amber-950 text-amber-300 border border-amber-700"
                        : "bg-red-950 text-red-300 border border-red-700"
                    }`}
                  >
                    {feed.stale ? "STALE FRAME" : feed.status}
                  </span>
                </div>
              </div>

              <div className="relative aspect-video bg-black flex items-center justify-center">
                {feed.status === "CONNECTED" || feed.status === "STALE" ? (
                  <>
                    <img
                      src={`/api/cameras/${feed.id}/mjpeg`}
                      alt={feed.name}
                      className="w-full h-full object-contain"
                    />
                    {/* Overlay detection bounding boxes for this feed */}
                    {(boxesByCamera[feed.id] ?? (idx === 0 ? boxes : [])).map((b, bi) => {
                      const fw = feed.frame_width || 640;
                      const fh = feed.frame_height || 480;
                      return (
                        <div
                          key={bi}
                          className="absolute border-2 border-amber-400 pointer-events-none"
                          style={{
                            left: `${(b.x1 / fw) * 100}%`,
                            top: `${(b.y1 / fh) * 100}%`,
                            width: `${((b.x2 - b.x1) / fw) * 100}%`,
                            height: `${((b.y2 - b.y1) / fh) * 100}%`,
                          }}
                        >
                          <span className="bg-amber-400 text-slate-950 text-[10px] font-bold px-1">
                            potential human {Math.round(b.confidence * 100)}%
                          </span>
                        </div>
                      );
                    })}
                    {feed.stale && (
                      <div className="absolute inset-0 bg-amber-950/60 flex items-center justify-center text-amber-200 font-bold text-sm">
                        STALE FRAME ({feed.frame_age_ms} ms old)
                      </div>
                    )}
                  </>
                ) : (
                  <div className="text-slate-400 text-xs font-mono flex flex-col items-center gap-1 p-4 text-center">
                    <AlertCircle className="w-5 h-5 text-slate-500" />
                    <span>{feed.status === "FAILED" ? `Feed failed: ${feed.error || "Unknown error"}` : "Not connected"}</span>
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
