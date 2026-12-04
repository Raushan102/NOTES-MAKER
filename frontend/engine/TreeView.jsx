"use client";

import { AnimatePresence, motion } from "framer-motion";

const SLOT = 104; // horizontal room for one node
const LEVEL = 92; // vertical room for one level
const RADIUS = 26;
const TOP = 64; // room above the root for the inserting badge
const PAD = 16;
const MOVE = { duration: 0.35, ease: "easeInOut" };

// In-order position gives x, depth gives y. The root is the only node that is
// nobody's child. `seen` stops a malformed tree from looping forever.
function placeNodes(nodes) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const childIds = new Set();
  for (const node of nodes) {
    if (node.left !== null) childIds.add(node.left);
    if (node.right !== null) childIds.add(node.right);
  }
  const root = nodes.find((node) => !childIds.has(node.id)) || nodes[0];
  const placed = new Map();
  const seen = new Set();
  let order = 0;
  let depth = 0;

  const walk = (id, level) => {
    if (id === null || !byId.has(id) || seen.has(id)) return;
    seen.add(id);
    const node = byId.get(id);
    walk(node.left, level + 1);
    placed.set(id, { order, level });
    order += 1;
    depth = Math.max(depth, level);
    walk(node.right, level + 1);
  };
  if (root) walk(root.id, 0);
  return { placed, count: order, depth };
}

// Draws one step of a tree lesson. `maxNodes` is the most nodes any step of
// the lesson shows, so the drawing keeps its size while nodes are inserted.
export default function TreeView({ view, maxNodes = 1 }) {
  const { nodes, current, visited, inserting, output } = view;
  const { placed, count, depth } = placeNodes(nodes);
  const visitedIds = new Set(visited);

  const total = Math.max(maxNodes, count, 1);
  const offset = (total - count) / 2;
  const x = (order) => PAD + (offset + order + 0.5) * SLOT;
  const y = (level) => TOP + PAD + RADIUS + level * LEVEL;
  const width = PAD * 2 + total * SLOT;
  const height = TOP + PAD * 2 + RADIUS * 2 + depth * LEVEL;

  const edges = [];
  for (const node of nodes) {
    const from = placed.get(node.id);
    if (!from) continue;
    for (const childId of [node.left, node.right]) {
      const to = childId === null ? null : placed.get(childId);
      if (!to) continue;
      edges.push({ key: `${node.id}-${childId}`, x1: x(from.order), y1: y(from.level), x2: x(to.order), y2: y(to.level) });
    }
  }

  const currentNode = nodes.find((node) => node.id === current);
  const label = currentNode
    ? `Tree with ${count} nodes; current node ${currentNode.value}`
    : `Tree with ${count} nodes`;

  return (
    <div className="w-full">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="mx-auto h-auto w-full max-w-[46rem]"
        role="img"
        aria-label={label}
      >
        {edges.map((edge) => (
          <motion.line
            key={edge.key}
            initial={{ x1: edge.x1, y1: edge.y1, x2: edge.x1, y2: edge.y1, opacity: 0 }}
            animate={{ x1: edge.x1, y1: edge.y1, x2: edge.x2, y2: edge.y2, opacity: 1 }}
            transition={MOVE}
            stroke="var(--color-ink)"
            strokeWidth="3"
            strokeLinecap="round"
          />
        ))}
        {nodes.map((node) => {
          const place = placed.get(node.id);
          if (!place) return null;
          const isCurrent = node.id === current;
          const fill = isCurrent
            ? "var(--color-butter)"
            : visitedIds.has(node.id)
              ? "var(--color-mint)"
              : "var(--color-paper)";
          return (
            <motion.g
              key={node.id}
              initial={{ x: x(place.order), y: y(place.level), opacity: 0, scale: 0.5 }}
              animate={{ x: x(place.order), y: y(place.level), opacity: 1, scale: 1 }}
              transition={MOVE}
            >
              <circle
                r={RADIUS}
                fill={fill}
                stroke="var(--color-ink)"
                strokeWidth={isCurrent ? 5 : 3}
              />
              <text
                textAnchor="middle"
                dominantBaseline="central"
                fontSize="22"
                fontWeight="700"
                fill="var(--color-ink)"
              >
                {node.value}
              </text>
            </motion.g>
          );
        })}
        <AnimatePresence>
          {inserting !== null && (
            <motion.g
              key={`inserting-${inserting}`}
              initial={{ opacity: 0, y: -10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={{ duration: 0.2 }}
            >
              <rect
                x={width / 2 - 86}
                y={10}
                width="172"
                height="38"
                rx="19"
                fill="var(--color-peach)"
                stroke="var(--color-ink)"
                strokeWidth="2.5"
                strokeDasharray="6 5"
              />
              <text
                x={width / 2}
                y={29}
                textAnchor="middle"
                dominantBaseline="central"
                fontSize="18"
                fontWeight="700"
                fill="var(--color-ink)"
              >
                {`inserting ${inserting}`}
              </text>
            </motion.g>
          )}
        </AnimatePresence>
      </svg>
      <div className="mt-3 flex flex-wrap items-center justify-center gap-2" aria-label="Output so far">
        <span className="text-sm font-bold">Output</span>
        {output.length === 0 ? (
          <span className="text-sm text-ink-soft">nothing yet</span>
        ) : (
          output.map((value, index) => (
            <motion.span
              key={`${index}-${value}`}
              initial={{ opacity: 0, scale: 0.6 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.2 }}
              className="chip bg-mint"
            >
              {value}
            </motion.span>
          ))
        )}
      </div>
    </div>
  );
}
