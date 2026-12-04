"use client";

import { useEffect, useRef } from "react";

// The code of the lesson with line numbers. The line of the current step is
// highlighted and scrolled into view inside this panel only, never the page.
export default function CodePanel({ code, line }) {
  const panelRef = useRef(null);
  const lineRef = useRef(null);

  useEffect(() => {
    const panel = panelRef.current;
    const active = lineRef.current;
    if (!panel || !active) return;
    const reduceMotion =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const top = Math.max(0, active.offsetTop - panel.clientHeight / 2 + active.clientHeight / 2);
    if (typeof panel.scrollTo === "function") {
      panel.scrollTo({ top, behavior: reduceMotion ? "auto" : "smooth" });
    } else {
      panel.scrollTop = top; // a test environment without scrolling
    }
  }, [line]);

  return (
    <div
      ref={panelRef}
      className="card relative max-h-[30rem] overflow-auto p-3"
      aria-label="Code"
    >
      <pre className="m-0 font-mono text-sm leading-7">
        <code>
          {code.map((text, index) => {
            const number = index + 1;
            const active = number === line;
            return (
              <div
                key={number}
                ref={active ? lineRef : null}
                aria-current={active ? "step" : undefined}
                className={`flex gap-4 rounded px-3 transition-colors duration-200 ${
                  active ? "bg-butter font-bold" : ""
                }`}
              >
                <span className="w-6 shrink-0 select-none text-right text-ink-soft">{number}</span>
                <span className="whitespace-pre">{text}</span>
              </div>
            );
          })}
        </code>
      </pre>
    </div>
  );
}
