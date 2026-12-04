"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import ArrayView from "./ArrayView";
import CodePanel from "./CodePanel";
import Narration from "./Narration";
import Player from "./Player";
import TreeView from "./TreeView";
import VarsBar from "./VarsBar";

const STEP_MS = 2000; // time per step at 1x

// One step: what to draw, its variables and its narration.
export function StepView({ step, maxNodes = 1 }) {
  return (
    <div className="space-y-4">
      <div className="card flex min-h-[17rem] items-center justify-center p-6">
        {step.view.type === "tree" ? (
          <TreeView view={step.view} maxNodes={maxNodes} />
        ) : (
          <ArrayView view={step.view} />
        )}
      </div>
      <VarsBar vars={step.vars} />
      <Narration step={step} />
    </div>
  );
}

// Plays a lesson. It draws only what the steps record: the view, the variables,
// the narration and the code line of each step.
export default function LessonPlayer({ lesson }) {
  const total = lesson.steps.length;
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const current = lesson.steps[Math.min(step, total - 1)];

  const maxNodes = useMemo(
    () =>
      Math.max(
        1,
        ...lesson.steps.map((item) => (item.view.type === "tree" ? item.view.nodes.length : 0)),
      ),
    [lesson],
  );

  // While playing, move on after a delay and stop at the last step.
  useEffect(() => {
    if (!playing) return undefined;
    const timer = setTimeout(() => {
      const next = Math.min(step + 1, total - 1);
      setStep(next);
      if (next >= total - 1) setPlaying(false);
    }, STEP_MS / speed);
    return () => clearTimeout(timer);
  }, [playing, step, total, speed]);

  const toggle = useCallback(() => {
    if (playing) {
      setPlaying(false);
      return;
    }
    if (step >= total - 1) setStep(0); // play again from the start
    setPlaying(true);
  }, [playing, step, total]);

  const goTo = useCallback(
    (index) => setStep(Math.max(0, Math.min(index, total - 1))),
    [total],
  );

  const restart = useCallback(() => {
    setPlaying(false);
    setStep(0);
  }, []);

  return (
    <section className="space-y-4" aria-label={`Lesson: ${lesson.title}`}>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <StepView step={current} maxNodes={maxNodes} />
        <CodePanel code={lesson.code} line={current.line} />
      </div>
      <Player
        step={step}
        total={total}
        playing={playing}
        speed={speed}
        onStep={goTo}
        onToggle={toggle}
        onRestart={restart}
        onSpeed={setSpeed}
      />
    </section>
  );
}
