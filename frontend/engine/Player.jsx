"use client";

import { useEffect } from "react";

const SPEEDS = [0.5, 1, 2];

// The controls under a lesson: Restart, Back, Play or Pause, Next, the speed
// and one dot per step. Left and right arrows change the step, space plays or
// pauses.
export default function Player({ step, total, playing, speed, onStep, onToggle, onRestart, onSpeed }) {
  useEffect(() => {
    function onKeyDown(event) {
      const target = event.target;
      if (target instanceof HTMLElement) {
        const tag = target.tagName;
        if (target.isContentEditable || tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
          return;
        }
        // A focused button or link already handles space itself.
        if (event.key === " " && target.closest("button, a")) return;
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        onStep(Math.min(step + 1, total - 1));
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        onStep(Math.max(step - 1, 0));
      } else if (event.key === " ") {
        event.preventDefault();
        onToggle();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [step, total, onStep, onToggle]);

  const atStart = step <= 0;
  const atEnd = step >= total - 1;

  return (
    <div className="card space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onRestart} className="btn btn-ghost" disabled={atStart && !playing}>
            Restart
          </button>
          <button type="button" onClick={() => onStep(step - 1)} className="btn btn-ghost" disabled={atStart}>
            Back
          </button>
          <button
            type="button"
            onClick={onToggle}
            className="btn btn-primary min-w-28"
            aria-pressed={playing}
          >
            {playing ? "Pause" : "Play"}
          </button>
          <button type="button" onClick={() => onStep(step + 1)} className="btn btn-ghost" disabled={atEnd}>
            Next
          </button>
        </div>
        <div className="flex items-center gap-2" role="group" aria-label="Playback speed">
          <span className="text-sm font-bold">Speed</span>
          {SPEEDS.map((value) => (
            <button
              key={value}
              type="button"
              onClick={() => onSpeed(value)}
              aria-pressed={speed === value}
              className={`rounded-full border-2 border-ink px-3 py-1 text-sm font-bold ${
                speed === value ? "bg-lilac" : "bg-paper"
              }`}
            >
              {value}×
            </button>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex flex-1 flex-wrap gap-1.5" role="group" aria-label="Steps">
          {Array.from({ length: total }, (_, index) => (
            <button
              key={index}
              type="button"
              onClick={() => onStep(index)}
              aria-label={`Go to step ${index + 1}`}
              aria-current={index === step ? "step" : undefined}
              className={`h-3 w-3 rounded-full border-2 border-ink transition-colors ${
                index === step ? "bg-ink" : index < step ? "bg-butter" : "bg-paper"
              }`}
            />
          ))}
        </div>
        <span className="text-sm font-bold">
          Step {step + 1} of {total}
        </span>
      </div>
    </div>
  );
}
