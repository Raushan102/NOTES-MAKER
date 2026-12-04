export default function Skeleton({ lines = 3, className = "" }) {
  return (
    <div className={`card animate-pulse p-6 ${className}`} aria-hidden="true">
      <div className="mb-4 h-6 w-1/3 rounded bg-ink/10" />
      {Array.from({ length: lines }).map((_, index) => (
        <div key={index} className="mb-3 h-4 w-full rounded bg-ink/10" />
      ))}
    </div>
  );
}
