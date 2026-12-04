"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import Skeleton from "@/components/Skeleton";
import StatusBadge from "@/components/StatusBadge";
import { getRemedial, getTopic } from "@/lib/api";
import { parseRemedial } from "@/lib/schema";

const PURPOSES = {
  misconception: { label: "Common mistake", className: "bg-rose" },
  counter_example: { label: "Counter-example", className: "bg-peach" },
  correct_idea: { label: "The right idea", className: "bg-mint" },
};

// One check question. Choosing an option shows whether it was right and why.
function CheckQuestion({ question, number }) {
  const [chosen, setChosen] = useState(null);
  const answered = chosen !== null;
  return (
    <li className="rounded-xl border-2 border-ink bg-cream p-4">
      <p className="font-bold">
        {number}. {question.stem}
      </p>
      <div className="mt-3 space-y-2">
        {question.options.map((option, index) => {
          const isCorrect = index === question.correct_index;
          const isChosen = index === chosen;
          let tone = "bg-paper";
          if (answered && isCorrect) tone = "bg-mint";
          else if (answered && isChosen) tone = "bg-rose";
          return (
            <button
              key={index}
              type="button"
              onClick={() => setChosen(index)}
              aria-pressed={isChosen}
              className={`flex w-full items-start gap-3 rounded-xl border-2 border-ink p-3 text-left ${tone}`}
            >
              <span className="font-bold">{String.fromCharCode(65 + index)}.</span>
              <span>{option.text}</span>
              {answered && isCorrect && <span className="chip ml-auto bg-paper">Correct</span>}
              {answered && isChosen && !isCorrect && (
                <span className="chip ml-auto bg-paper">Your answer</span>
              )}
            </button>
          );
        })}
      </div>
      {answered && (
        <p className="mt-3" role="status">
          <span className="font-bold">
            {chosen === question.correct_index ? "Correct. " : "Not quite. "}
          </span>
          {question.explanation}
        </p>
      )}
    </li>
  );
}

export default function RemedialPage() {
  const { slug } = useParams();
  // The key makes a different topic a fresh page.
  return <RemedialView key={slug} slug={slug} />;
}

function RemedialView({ slug }) {
  const [data, setData] = useState(null);
  const [title, setTitle] = useState(slug);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    let ignore = false;
    (async () => {
      try {
        const topic = await getTopic(slug).catch(() => null);
        if (ignore) return;
        if (topic) setTitle(topic.title);
        let raw;
        try {
          raw = await getRemedial(slug);
        } catch (caught) {
          if (ignore) return;
          if (caught.status === 404) setMissing(true);
          else setError(caught.message);
          return;
        }
        if (ignore) return;
        const parsed = parseRemedial(raw);
        if (parsed.ok) setData(parsed.data);
        else setError(parsed.error);
      } catch (caught) {
        if (!ignore) setError(caught.message);
      } finally {
        if (!ignore) setLoading(false);
      }
    })();
    return () => {
      ignore = true;
    };
  }, [slug]);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold">{title}</h1>
          <p className="mt-1 text-ink-soft">Remedial notes</p>
          {data && (
            <div className="mt-2 flex flex-wrap gap-2">
              <StatusBadge status={data.status} />
              <span className="chip bg-paper">Version {data.version}</span>
              {data.model_used && <span className="chip bg-sky">Source: {data.model_used}</span>}
            </div>
          )}
        </div>
        <div className="flex flex-wrap gap-3">
          <Link href={`/topic/${slug}`} className="btn btn-ghost">
            Back to the lesson
          </Link>
          <Link href={`/tests?topic=${slug}`} className="btn btn-ghost">
            Take a quiz
          </Link>
        </div>
      </header>

      {loading && (
        <div className="space-y-4">
          <Skeleton lines={5} />
          <Skeleton lines={5} />
        </div>
      )}

      {!loading && error && (
        <ErrorMessage title="The remedial notes could not be loaded" message={error} />
      )}

      {!loading && missing && (
        <div className="card p-6">
          <h2 className="text-xl font-bold">No remedial notes yet</h2>
          <p className="mt-2">
            They are written when a test shows this topic is weak. Take a test on this topic to
            find out.
          </p>
          <Link href={`/tests?topic=${slug}`} className="btn btn-primary mt-4">
            Take a quiz
          </Link>
        </div>
      )}

      {!loading && data && (
        <>
          <section className="card p-6" aria-label="Remedial notes">
            <h2 className="text-2xl font-bold">{data.notes.title}</h2>
            <div className="mt-4 space-y-4">
              {data.notes.sections.map((section, index) => {
                const purpose = PURPOSES[section.purpose] || {
                  label: section.purpose,
                  className: "bg-paper",
                };
                return (
                  <div key={`${index}-${section.heading}`} className="rounded-xl border-2 border-ink bg-cream p-4">
                    <span className={`chip ${purpose.className}`}>{purpose.label}</span>
                    <h3 className="mt-2 font-bold">{section.heading}</h3>
                    <p className="mt-1 text-sm">{section.body}</p>
                    {section.example && (
                      <p className="mt-2 rounded-lg border-2 border-ink bg-lilac px-3 py-2 text-sm">
                        {section.example}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </section>

          <section className="card p-6" aria-label="Check questions">
            <h2 className="text-2xl font-bold">Check yourself</h2>
            <ul className="mt-4 space-y-4">
              {data.notes.check_questions.map((question, index) => (
                <CheckQuestion key={index} question={question} number={index + 1} />
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
