export default function ErrorMessage({ title = "Something went wrong", message, reason, onRetry }) {
  return (
    <div className="card bg-rose p-5" role="alert">
      <h2 className="text-lg font-bold">{title}</h2>
      {message && <p className="mt-1">{message}</p>}
      {reason && (
        <p className="mt-3">
          <span className="chip bg-paper">{reason}</span>
        </p>
      )}
      {onRetry && (
        <button type="button" onClick={onRetry} className="btn btn-ghost mt-4">
          Try again
        </button>
      )}
    </div>
  );
}
