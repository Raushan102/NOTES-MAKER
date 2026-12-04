"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import JobProgress from "@/components/JobProgress";
import Skeleton from "@/components/Skeleton";
import { createTest, getTopics, submitAnswers } from "@/lib/api";
import { parseSubmission, parseTest } from "@/lib/schema";

function hasQuiz(topic) {
  return Boolean(topic.content && topic.content.questions);
}

export default function TestsPage() {
  return (
    <Suspense fallback={<Skeleton lines={5} />}>
      <TestsView />
    </Suspense>
  );
}

function PickTopics({ topics, selected, onToggle, onStart, starting, topicsError, startError, onRetry }) {
  const testable = topics.filter(hasQuiz);
  return (
    <section className="card p-6">
      <h1 className="text-3xl font-bold">Tests</h1>
      <p className="mt-2 max-w-3xl">
        Pick the topics to be tested on. Every topic has five questions. A topic you score
        low on gets remedial notes.
      </p>
      {topicsError && (
        <div className="mt-4">
          <ErrorMessage
            title="The topics could not be loaded"
            message={topicsError}
            onRetry={onRetry}
          />
        </div>
      )}
      {startError && (
        <div className="mt-4">
          <ErrorMessage title="The test could not be started" message={startError} />
        </div>
      )}
      {!topicsError && testable.length === 0 && (
        <p className="mt-4">
          No topic has a quiz yet. Generate the content of a topic first.
        </p>
      )}
      {testable.length > 0 && (
        <ul className="mt-4 space-y-2">
          {topics.map((topic) => {
            const ready = hasQuiz(topic);
            return (
              <li key={topic.id}>
                <label
                  className={`flex items-center gap-3 rounded-xl border-2 border-ink p-3 ${
                    ready ? "cursor-pointer bg-cream" : "bg-paper opacity-60"
                  }`}
                >
                  <input
                    type="checkbox"
                    className="h-5 w-5 accent-ink"
                    checked={selected.includes(topic.slug)}
                    onChange={() => onToggle(topic.slug)}
                    disabled={!ready}
                  />
                  <span className="font-bold">{topic.title}</span>
                  {!ready && <span className="chip bg-paper">No quiz yet</span>}
                </label>
              </li>
            );
          })}
        </ul>
      )}
      <div className="mt-5 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={onStart}
          className="btn btn-primary"
          disabled={starting || selected.length === 0}
        >
          {starting ? "Starting…" : "Start test"}
        </button>
        <Link href="/topics" className="btn btn-ghost">
          Back to topics
        </Link>
      </div>
    </section>
  );
}

function AnswerForm({ test, answers, onChoose, onSubmit, onCancel, submitting, error }) {
  const answered = test.questions.filter((question) => answers[question.id] !== undefined).length;
  const complete = answered === test.questions.length;
  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <div className="card p-5">
        <h1 className="text-2xl font-bold">Your test</h1>
        <p className="mt-1">
          {answered} of {test.questions.length} answered
        </p>
      </div>
      {test.questions.map((question, index) => (
        <fieldset key={question.id} className="card p-5">
          <legend className="sr-only">
            Question {index + 1} about {question.topic_title}
          </legend>
          <p className="text-sm font-bold text-ink-soft">
            {question.topic_title} · {question.difficulty}
          </p>
          <p className="mt-1 font-bold">
            {index + 1}. {question.stem}
          </p>
          <div className="mt-3 space-y-2">
            {question.options.map((option, optionIndex) => (
              <label
                key={optionIndex}
                className="flex cursor-pointer items-start gap-3 rounded-xl border-2 border-ink bg-cream p-3"
              >
                <input
                  type="radio"
                  className="mt-1 h-5 w-5 accent-ink"
                  name={`question-${question.id}`}
                  value={optionIndex}
                  checked={answers[question.id] === optionIndex}
                  onChange={() => onChoose(question.id, optionIndex)}
                />
                <span>{option}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      {error && <ErrorMessage title="The test could not be submitted" message={error} />}
      <div className="flex flex-wrap gap-3">
        <button type="submit" className="btn btn-primary" disabled={submitting || !complete}>
          {submitting ? "Marking…" : "Submit answers"}
        </button>
        <button type="button" className="btn btn-ghost" onClick={onCancel} disabled={submitting}>
          Cancel
        </button>
      </div>
      {!complete && <p className="text-sm">Answer every question to submit the test.</p>}
    </form>
  );
}

function ResultView({ test, result, topics, remedialDone, onRemedialDone, onRestart }) {
  const resultById = Object.fromEntries(result.results.map((item) => [item.question_id, item]));
  const titleOf = (slug) => {
    const row = result.performance.find((item) => item.slug === slug);
    if (row) return row.title;
    const topic = topics.find((item) => item.slug === slug);
    return topic ? topic.title : slug;
  };
  const remedial = Object.entries(result.remedial);
  return (
    <section className="space-y-4" aria-live="polite">
      <div className="card p-6">
        <h1 className="text-3xl font-bold">
          You got {result.correct} of {result.total} right
        </h1>
        <p className="mt-1">{Math.round(result.score * 100)}%</p>
        <div className="mt-4 flex flex-wrap gap-3">
          <button type="button" onClick={onRestart} className="btn btn-primary">
            Take another test
          </button>
          <Link href="/performance" className="btn btn-ghost">
            See performance
          </Link>
        </div>
      </div>

      {result.performance.length > 0 && (
        <div className="card p-5">
          <h2 className="text-xl font-bold">Topic scores</h2>
          <ul className="mt-3 space-y-2">
            {result.performance.map((row) => (
              <li key={row.slug} className="flex flex-wrap items-center gap-3">
                <Link href={`/topic/${row.slug}`} className="font-bold underline">
                  {row.title}
                </Link>
                <span className="chip bg-sky">
                  {Math.round(row.score * 100)}% after {row.answers} answers
                </span>
                {row.is_weak && <span className="chip bg-rose">Weak</span>}
                {row.is_mastered && <span className="chip bg-mint">Mastered</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {remedial.length > 0 && (
        <div className="card p-5">
          <h2 className="text-xl font-bold">Remedial notes</h2>
          <ul className="mt-3 space-y-3">
            {remedial.map(([slug, state]) => {
              const jobId = result.remedial_job_ids[slug];
              return (
                <li key={slug} className="space-y-2">
                  <p className="font-bold">{titleOf(slug)}</p>
                  {state === "skipped_limit" && (
                    <p>
                      The daily generation limit is reached, so no remedial notes were started.
                      Try again tomorrow.
                    </p>
                  )}
                  {state === "failed" && (
                    <p>The remedial notes could not be started. Try again later.</p>
                  )}
                  {state === "queued" && !jobId && (
                    <p>Remedial notes are already being written for this topic.</p>
                  )}
                  {state === "queued" && jobId && !remedialDone[slug] && (
                    <JobProgress
                      jobId={jobId}
                      label="Writing remedial notes"
                      onDone={() => onRemedialDone(slug)}
                    />
                  )}
                  {state === "queued" && remedialDone[slug] && (
                    <Link href={`/topic/${slug}/remedial`} className="btn btn-ghost">
                      Read the remedial notes
                    </Link>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="card p-5">
        <h2 className="text-xl font-bold">Answers</h2>
        <ol className="mt-3 space-y-4">
          {test.questions.map((question, index) => {
            const item = resultById[question.id];
            if (!item) return null;
            return (
              <li key={question.id}>
                <p className="text-sm font-bold text-ink-soft">{question.topic_title}</p>
                <p className="font-bold">
                  {index + 1}. {question.stem}
                </p>
                <ul className="mt-2 space-y-1">
                  {question.options.map((option, optionIndex) => {
                    const isCorrect = item.correct_index === optionIndex;
                    const isChosen = item.chosen_index === optionIndex;
                    let tone = "border-transparent";
                    if (isCorrect) tone = "border-ink bg-mint";
                    else if (isChosen) tone = "border-ink bg-rose";
                    return (
                      <li key={optionIndex} className={`rounded-lg border-2 px-3 py-1 ${tone}`}>
                        {option}
                        {isCorrect && <span className="chip ml-2 bg-paper">Correct answer</span>}
                        {isChosen && !isCorrect && (
                          <span className="chip ml-2 bg-paper">Your answer</span>
                        )}
                      </li>
                    );
                  })}
                </ul>
                <p className="mt-2 text-sm">{item.explanation}</p>
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}

function TestsView() {
  const searchParams = useSearchParams();
  const wanted = searchParams.get("topic");
  const [topics, setTopics] = useState([]);
  const [selected, setSelected] = useState([]);
  const [loading, setLoading] = useState(true);
  const [topicsError, setTopicsError] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [starting, setStarting] = useState(false);
  const [test, setTest] = useState(null);
  const [answers, setAnswers] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState(null);
  const [result, setResult] = useState(null);
  const [remedialDone, setRemedialDone] = useState({});

  useEffect(() => {
    let ignore = false;
    (async () => {
      try {
        const list = await getTopics(false);
        if (ignore) return;
        setTopics(list);
        const testable = list.filter(hasQuiz).map((topic) => topic.slug);
        setSelected(wanted && testable.includes(wanted) ? [wanted] : testable);
        setTopicsError(null);
      } catch (caught) {
        if (ignore) return;
        setTopics([]);
        setTopicsError(caught.message);
      } finally {
        if (!ignore) setLoading(false);
      }
    })();
    return () => {
      ignore = true;
    };
  }, [wanted, reloadKey]);

  function retry() {
    setLoading(true);
    setReloadKey((key) => key + 1);
  }

  function toggle(slug) {
    setSelected((current) =>
      current.includes(slug) ? current.filter((item) => item !== slug) : [...current, slug],
    );
  }

  function restart() {
    setTest(null);
    setResult(null);
    setAnswers({});
    setSubmitError(null);
    setRemedialDone({});
  }

  async function start() {
    setStarting(true);
    setSubmitError(null);
    try {
      const parsed = parseTest(await createTest(selected));
      if (!parsed.ok) {
        setSubmitError(parsed.error);
        return;
      }
      setAnswers({});
      setResult(null);
      setRemedialDone({});
      setTest(parsed.data);
    } catch (caught) {
      setSubmitError(caught.message);
    } finally {
      setStarting(false);
    }
  }

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);
    setSubmitError(null);
    try {
      const payload = test.questions.map((question) => ({
        question_id: question.id,
        chosen_index: answers[question.id],
      }));
      const parsed = parseSubmission(await submitAnswers(test.id, payload));
      if (!parsed.ok) {
        setSubmitError(parsed.error);
        return;
      }
      setResult(parsed.data);
    } catch (caught) {
      setSubmitError(caught.message);
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton lines={4} />
        <Skeleton lines={4} />
      </div>
    );
  }

  if (result) {
    return (
      <ResultView
        test={test}
        result={result}
        topics={topics}
        remedialDone={remedialDone}
        onRemedialDone={(slug) => setRemedialDone((current) => ({ ...current, [slug]: true }))}
        onRestart={restart}
      />
    );
  }

  if (test) {
    return (
      <AnswerForm
        test={test}
        answers={answers}
        onChoose={(questionId, optionIndex) =>
          setAnswers((current) => ({ ...current, [questionId]: optionIndex }))
        }
        onSubmit={submit}
        onCancel={restart}
        submitting={submitting}
        error={submitError}
      />
    );
  }

  return (
    <div className="space-y-4">
      <PickTopics
        topics={topics}
        selected={selected}
        onToggle={toggle}
        onStart={start}
        starting={starting}
        topicsError={topicsError}
        startError={submitError}
        onRetry={retry}
      />
    </div>
  );
}
