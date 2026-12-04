"use client";

import { AnimatePresence, motion } from "framer-motion";

// The narration of the current step in large type, its fact in smaller type.
// A step without narration shows its fact as the main sentence.
export default function Narration({ step }) {
  const hasNarration = Boolean(step.narration);
  return (
    <div className="min-h-[7.5rem]" aria-live="polite">
      <AnimatePresence mode="wait" initial={false}>
        <motion.div
          key={step.fact}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.18 }}
        >
          <p className="text-xl font-medium leading-relaxed">{step.narration || step.fact}</p>
          {hasNarration && <p className="mt-2 text-sm text-ink-soft">{step.fact}</p>}
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
