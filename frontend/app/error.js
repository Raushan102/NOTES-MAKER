"use client";

export default function Error({ reset }) {
  return (
    <div className="card bg-rose p-6" role="alert">
      <h1 className="text-2xl font-bold">Something went wrong on this page.</h1>
      <p className="mt-2">The page could not be shown. Try again, or go back to Home.</p>
      <button type="button" onClick={() => reset()} className="btn btn-ghost mt-4">
        Try again
      </button>
    </div>
  );
}
