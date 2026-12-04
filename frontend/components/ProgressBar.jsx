export default function ProgressBar({ percent, label }) {
  const value = Math.max(0, Math.min(100, Math.round(percent || 0)));
  return (
    <div className="card p-4" role="status" aria-live="polite">
      <div className="mb-2 flex items-center justify-between gap-4 text-sm font-bold">
        <span>{label}</span>
        <span>{value}%</span>
      </div>
      <div
        className="h-4 w-full overflow-hidden rounded-full border-2 border-ink bg-paper"
        role="progressbar"
        aria-label={label}
        aria-valuenow={value}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full bg-butter transition-[width] duration-300"
          style={{ width: `${value}%` }}
        />
      </div>
    </div>
  );
}
