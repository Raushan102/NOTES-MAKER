const STYLES = {
  approved: { label: "Approved", className: "bg-mint" },
  fallback: { label: "Fallback", className: "bg-butter" },
  none: { label: "No content", className: "bg-paper" },
};

/**
 * approved: every kind of content this topic needs was written by the AI.
 * fallback: at least one kind is the seed content.
 * none: nothing has been generated yet.
 */
export function contentStatus(topic) {
  const kinds = topic.tracer_key ? ["notes", "lesson", "questions"] : ["notes", "questions"];
  const statuses = kinds.map((kind) => (topic.content ? topic.content[kind] : null));
  if (statuses.every((status) => status === "approved")) return "approved";
  if (statuses.some((status) => status === "approved" || status === "fallback")) return "fallback";
  return "none";
}

export default function StatusBadge({ status }) {
  const style = STYLES[status] || STYLES.none;
  return <span className={`chip ${style.className}`}>{style.label}</span>;
}
