const LEVELS = {
  new: { label: "New", className: "bg-paper" },
  learning: { label: "Learning", className: "bg-sky" },
  weak: { label: "Weak", className: "bg-rose" },
  mastered: { label: "Mastered", className: "bg-mint" },
};

export default function ProgressMark({ progress }) {
  const level = LEVELS[progress.level] || LEVELS.new;
  const hasScore = progress.answers > 0 && progress.score !== null && progress.score !== undefined;
  const score = hasScore ? ` · ${Math.round(progress.score * 100)}%` : "";
  const title = hasScore
    ? `${progress.answers} answers, score ${Math.round(progress.score * 100)}%`
    : "No answers yet";
  return (
    <span className={`chip ${level.className}`} title={title}>
      {level.label}
      {score}
    </span>
  );
}
