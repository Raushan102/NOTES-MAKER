"use client";

import Link from "next/link";
import { useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import { postSyllabus } from "@/lib/api";
import { reasonText } from "@/lib/reasons";
import { SAMPLE_SYLLABUS } from "@/lib/sampleSyllabus";

function formatDate(value) {
  return new Date(`${value}T00:00:00`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export default function HomePage() {
  const [text, setText] = useState("");
  const [deadline, setDeadline] = useState("");
  const [hours, setHours] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body = await postSyllabus({
        text,
        deadline: deadline || null,
        hours_per_week: hours ? Number(hours) : null,
      });
      setResult(body);
    } catch (caught) {
      setResult(null);
      setError(caught.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-8">
      <section className="card p-6">
        <h1 className="text-3xl font-bold">Paste your syllabus</h1>
        <p className="mt-2 max-w-3xl">
          Notes Maker turns it into topics with short notes and an animated lesson for each one
          that has an animation.
        </p>
        <form onSubmit={submit} className="mt-6 space-y-4">
          <div>
            <label htmlFor="syllabus" className="mb-1 block font-bold">
              Syllabus
            </label>
            <textarea
              id="syllabus"
              className="field min-h-56"
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder="Unit 1: Searching&#10;- Linear search&#10;- Binary search"
              required
            />
          </div>
          <div className="flex flex-wrap items-end gap-4">
            <div>
              <label htmlFor="deadline" className="mb-1 block font-bold">
                Deadline (optional)
              </label>
              <input
                id="deadline"
                type="date"
                className="field"
                value={deadline}
                onChange={(event) => setDeadline(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="hours" className="mb-1 block font-bold">
                Hours per week (optional)
              </label>
              <input
                id="hours"
                type="number"
                min="1"
                max="60"
                step="0.5"
                className="field"
                value={hours}
                onChange={(event) => setHours(event.target.value)}
              />
            </div>
          </div>
          <div className="flex flex-wrap gap-3">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Reading the syllabus…" : "Make my topics"}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setText(SAMPLE_SYLLABUS)}
              disabled={busy}
            >
              Use sample syllabus
            </button>
          </div>
        </form>
      </section>

      {error && <ErrorMessage title="The syllabus could not be read" message={error} />}

      {result && (
        <section className="space-y-4" aria-live="polite">
          <div className="card p-5">
            <h2 className="text-xl font-bold">
              {result.topics.length} {result.topics.length === 1 ? "topic" : "topics"} ready
            </h2>
            {result.source === "fallback" && (
              <p className="mt-2">
                {result.message}
                {reasonText(result.reason) && (
                  <span className="chip ml-2 bg-peach">{reasonText(result.reason)}</span>
                )}
              </p>
            )}
            <Link href="/topics" className="btn btn-ghost mt-4">
              See all topics
            </Link>
          </div>
          {result.units.map((unit) => (
            <div key={unit.title} className="card p-5">
              <h3 className="text-lg font-bold">{unit.title}</h3>
              <ul className="mt-3 space-y-2">
                {unit.topics.map((topic) => (
                  <li key={topic.slug} className="flex flex-wrap items-center gap-3">
                    <Link href={`/topic/${topic.slug}`} className="font-bold underline">
                      {topic.title}
                    </Link>
                    {topic.planned_date && (
                      <span className="chip bg-sky">Planned for {formatDate(topic.planned_date)}</span>
                    )}
                    {!topic.tracer_key && <span className="chip bg-paper">Notes only</span>}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
