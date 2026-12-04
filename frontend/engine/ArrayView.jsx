"use client";

import { motion } from "framer-motion";

const MARK_COLORS = {
  low: "bg-sky",
  mid: "bg-butter",
  high: "bg-lilac",
  i: "bg-peach",
  j: "bg-peach",
  "j+1": "bg-peach",
};

const SLIDE = { duration: 0.35, ease: "easeInOut" };

// Draws one step of an array lesson: the cells, the named pointers under them,
// and the state the step records (dim, found, compared, swapped, sorted_from).
export default function ArrayView({ view }) {
  const { values, marks, dim, found, swapped, compared, sorted_from: sortedFrom } = view;
  const dimmed = new Set(dim);
  const swappedIndexes = new Set(swapped || []);
  const comparedIndexes = new Set(compared || []);

  const labels = new Map();
  for (const [name, at] of Object.entries(marks)) {
    if (!labels.has(at)) labels.set(at, []);
    labels.get(at).push(name);
  }

  // A cell keeps its identity when two values swap, so it can slide across.
  const seen = new Map();
  const cells = values.map((value, index) => {
    const occurrence = seen.get(value) || 0;
    seen.set(value, occurrence + 1);
    return { index, value, id: `cell-${value}-${occurrence}` };
  });

  const pointerText = Object.entries(marks)
    .map(([name, at]) => `${name} at index ${at}`)
    .join(", ");

  return (
    <div
      className="mx-auto grid w-full gap-2"
      style={{
        gridTemplateColumns: `repeat(${values.length}, minmax(0, 1fr))`,
        maxWidth: `${values.length * 4.5}rem`,
      }}
      role="img"
      aria-label={`Array of ${values.length} values${pointerText ? `; ${pointerText}` : ""}`}
    >
      {cells.map((cell) => {
        const isFound = found === cell.index;
        const isSorted = sortedFrom !== null && cell.index >= sortedFrom;
        let color = "bg-paper";
        if (isFound) color = "bg-mint";
        else if (swappedIndexes.has(cell.index)) color = "bg-peach";
        else if (isSorted) color = "bg-mint-soft";

        return (
          <div key={cell.index} className="flex flex-col items-center gap-1">
            <span className="text-xs text-ink-soft">{cell.index}</span>
            <motion.div
              layoutId={cell.id}
              transition={SLIDE}
              className={`flex aspect-square w-full max-w-16 items-center justify-center rounded-xl border-2 border-ink text-xl font-bold ${color} ${
                comparedIndexes.has(cell.index) ? "ring-4 ring-ink/40" : ""
              } ${dimmed.has(cell.index) ? "opacity-35" : ""}`}
              style={{ boxShadow: "0 3px 0 0 var(--color-ink)" }}
            >
              {cell.value}
            </motion.div>
            <div className="flex min-h-8 flex-col items-center gap-1">
              {(labels.get(cell.index) || []).map((name) => (
                <motion.span
                  key={name}
                  layoutId={`mark-${name}`}
                  transition={SLIDE}
                  className={`chip ${MARK_COLORS[name] || "bg-paper"}`}
                >
                  {name}
                </motion.span>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
