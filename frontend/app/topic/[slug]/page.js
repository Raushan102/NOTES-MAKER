"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import ProgressBar from "@/components/ProgressBar";
import Skeleton from "@/components/Skeleton";
import StatusBadge from "@/components/StatusBadge";
import LessonPlayer from "@/engine/LessonPlayer";
import { generateTopic, getJob, getLesson, getTopic, streamJobEvents } from "@/lib/api";
import { reasonText } from "@/lib/reasons";
import { parseLessonResponse } from "@/lib/schema";

// Reads the lesson of a topic. It never throws; it says what it found:
// {kind: "lesson", data}, {kind: "missing", topic} (404) or {kind: "error", message}.
async function fetchLesson(slug) {
  try {
    const parsed = parseLessonResponse(await getLesson(slug));
    return parsed.ok ? { kind: "lesson", data: parsed.data } : { kind: "error", message: parsed.error };
  } catch (caught) {
    if (caught.status !== 404) return { kind: "error", message: caught.message };
    // No content yet. The topic itself may still be there.
    try {
      return { kind: "missing", topic: await getTopic(slug) };
    } catch {
      return { kind: "error", message: `There is no topic called "${slug}".` };
    }
  }
}

function SourceBadge({ lesson }) {
  const source = lesson.generated_by.lesson || lesson.generated_by.notes || null;
  if (!source) return null;
  return <span className="chip bg-sky">{source === "seed" ? "Source: seed" : `Source: ${source}`}</span>;
}

function NotesCard({ notes }) {
  return (
    <section className="card p-6" aria-label="Notes">
      <h2 className="text-2xl font-bold">{notes.title}</h2>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        {notes.sections.map((section, index) => (
          <div key={`${index}-${section.heading}`} className="rounded-xl border-2 border-ink bg-cream p-4">
            <h3 className="font-bold">{section.heading}</h3>
            <p className="mt-1 text-sm">{section.body}</p>
            {section.example && (
              <p className="mt-2 rounded-lg border-2 border-ink bg-lilac px-3 py-2 text-sm">
                {section.example}
              </p>
            )}
          </div>
        ))}
      </div>
      <h3 className="mt-5 font-bold">Key points</h3>
      <ul className="mt-2 space-y-1">
        {notes.key_points.map((point, index) => (
          <li key={`${index}-${point}`} className="flex gap-2">
            <span aria-hidden="true">•</span>
            <span>{point}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function stageText(stage) {
  if (!stage) return "Working";
  return stage.charAt(0).toUpperCase() + stage.slice(1);
}

export default function TopicPage() {
  const { slug } = useParams();
  // The key makes a different topic a fresh page, so nothing of the old one is shown.
  return <TopicView key={slug} slug={slug} />;
}

function TopicView({ slug }) {
  const [lesson, setLesson] = useState(null);
  const [topic, setTopic] = useState(null); // for the title when there is no lesson yet
  const [loadCount, setLoadCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [missing, setMissing] = useState(false);
  const [job, setJob] = useState(null);
  const [jobError, setJobError] = useState(null);
  const [notice, setNotice] = useState(null);
  const streamRef = useRef(null);

  const show = useCallback((result) => {
    if (result.kind === "lesson") {
      setLesson(result.data);
      setTopic(null);
      setLoadCount((count) => count + 1);
    } else if (result.kind === "missing") {
      setLesson(null);
      setTopic(result.topic);
      setMissing(true);
    } else {
      setLesson(null);
      setLoadError(result.message);
    }
    setLoading(false);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    setMissing(false);
    show(await fetchLesson(slug));
  }, [slug, show]);

  useEffect(() => {
    let ignore = false;
    (async () => {
      const result = await fetchLesson(slug);
      if (!ignore) show(result);
    })();
    return () => {
      ignore = true;
      if (streamRef.current) streamRef.current.abort();
    };
  }, [slug, show]);

  async function generate() {
    if (streamRef.current) streamRef.current.abort();
    const controller = new AbortController();
    streamRef.current = controller;
    setJob({ status: "queued", stage: "Starting", percent: 0 });
    setJobError(null);
    setNotice(null);
    try {
      const started = await generateTopic(slug, true);
      if (!started.job_id) {
        // Approved content already exists and came back with the answer.
        await load();
        setNotice(started.message);
        setJob(null);
        return;
      }
      await streamJobEvents(started.job_id, {
        signal: controller.signal,
        onEvent: ({ data }) => setJob(data),
      });
      if (controller.signal.aborted) return;
      const final = await getJob(started.job_id);
      if (final.status === "done") {
        await load();
        setNotice("The AI wrote new content for this topic.");
      } else if (final.status === "failed") {
        const result = final.result || {};
        setJobError({
          detail: result.detail || final.error || "The generation failed.",
          reason: result.message || null,
        });
      } else {
        setNotice("The job is still running. Reload the page in a moment to see the result.");
      }
      setJob(null);
    } catch (caught) {
      if (caught.name === "AbortError") return;
      setJob(null);
      setJobError({ detail: caught.message, reason: null });
    }
  }

  const generating = job !== null;
  const title = lesson ? lesson.topic.title : topic ? topic.title : slug;
  const status = lesson ? lesson.status.lesson || lesson.status.notes || "none" : "none";

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          {lesson && lesson.topic.unit_title && (
            <p className="text-sm text-ink-soft">{lesson.topic.unit_title}</p>
          )}
          <h1 className="text-3xl font-bold">{title}</h1>
          {lesson && (
            <div className="mt-2 flex flex-wrap gap-2">
              <StatusBadge status={status} />
              <SourceBadge lesson={lesson} />
            </div>
          )}
        </div>
        <div className="flex flex-wrap gap-3">
          <Link href={`/tests?topic=${slug}`} className="btn btn-ghost">
            Take a quiz
          </Link>
          <Link href={`/topic/${slug}/remedial`} className="btn btn-ghost">
            Remedial notes
          </Link>
          <button type="button" onClick={generate} className="btn btn-primary" disabled={generating}>
            {generating ? "Generating…" : "Generate with AI"}
          </button>
        </div>
      </header>

      {job && <ProgressBar percent={job.percent} label={stageText(job.stage)} />}

      {jobError && (
        <ErrorMessage
          title="The AI could not write this topic"
          message={jobError.detail}
          reason={jobError.reason ? `${reasonText(jobError.reason)} (${jobError.reason})` : null}
        />
      )}

      {notice && (
        <p className="card bg-mint p-4 font-bold" role="status">
          {notice}
        </p>
      )}

      {loading && (
        <div className="space-y-4">
          <Skeleton lines={5} />
          <Skeleton lines={8} />
        </div>
      )}

      {!loading && loadError && (
        <ErrorMessage title="The lesson could not be loaded" message={loadError} onRetry={load} />
      )}

      {!loading && missing && (
        <div className="card p-6">
          <h2 className="text-xl font-bold">No lesson yet</h2>
          <p className="mt-2">
            This topic has no content. Generate it with the AI to get notes and a lesson.
          </p>
          <button type="button" onClick={generate} className="btn btn-primary mt-4" disabled={generating}>
            Generate with AI
          </button>
        </div>
      )}

      {!loading && lesson && (
        <>
          {lesson.notes && <NotesCard notes={lesson.notes} />}
          {lesson.lesson ? (
            <LessonPlayer key={loadCount} lesson={lesson.lesson} />
          ) : (
            <p className="card p-6">This topic has no animation, only notes and a quiz.</p>
          )}
        </>
      )}
    </div>
  );
}
