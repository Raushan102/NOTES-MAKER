"use client";

import { motion } from "framer-motion";

function format(value) {
  return Array.isArray(value) ? `[${value.join(", ")}]` : String(value);
}

// The variables of the current step, one chip each.
export default function VarsBar({ vars }) {
  const entries = Object.entries(vars);
  if (entries.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2" aria-label="Variables">
      {entries.map(([name, value]) => (
        <motion.span
          key={name}
          layout
          initial={{ opacity: 0, scale: 0.8 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.2 }}
          className="rounded-lg border-2 border-ink bg-sky px-3 py-1 text-sm"
        >
          <span className="font-bold">{name}</span>
          <span> = {format(value)}</span>
        </motion.span>
      ))}
    </div>
  );
}
