"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import ProgressMark from "@/components/ProgressMark";
import Skeleton from "@/components/Skeleton";
import StatusBadge, { contentStatus } from "@/components/StatusBadge";
import { getTopics } from "@/lib/api";

export default function TopicsPage() {
  const [topics, setTopics] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showEarlier, setShowEarlier] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let ignore = false;
    (async () => {
      try {
        const list = await getTopics(showEarlier);
        if (ignore) return;
        setTopics(list);
        setError(null);
      } catch (caught) {
        if (ignore) return;
        setTopics([]);
        setError(caught.message);
      } finally {
        if (!ignore) setLoading(false);
      }
    })();
    return () => {
      ignore = true;
    };
  }, [showEarlier, reloadKey]);

  function retry() {
    setLoading(true);
    setReloadKey((key) => key + 1);
  }

  function toggleEarlier(event) {
    setLoading(true);
    setShowEarlier(event.target.checked);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-3xl font-bold">Topics</h1>
        <label className="flex items-center gap-2 text-sm font-bold">
          <input
            type="checkbox"
            className="h-5 w-5 accent-ink"
            checked={showEarlier}
            onChange={toggleEarlier}
          />
          Show topics from earlier syllabi
        </label>
      </div>

      {loading && (
        <div className="space-y-4">
          <Skeleton lines={2} />
          <Skeleton lines={2} />
          <Skeleton lines={2} />
        </div>
      )}

      {!loading && error && (
        <ErrorMessage title="The topics could not be loaded" message={error} onRetry={retry} />
      )}

      {!loading && !error && topics.length === 0 && (
        <div className="card p-6">
          <h2 className="text-xl font-bold">No topics yet</h2>
          <p className="mt-2">Paste a syllabus on the home page to make your topics.</p>
          <Link href="/" className="btn btn-ghost mt-4">
            Go to Home
          </Link>
        </div>
      )}

      {!loading && !error && topics.length > 0 && (
        <ul className="space-y-3">
          {topics.map((topic) => (
            <li key={topic.id} className="card p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  {topic.unit_title && <p className="text-sm text-ink-soft">{topic.unit_title}</p>}
                  <Link href={`/topic/${topic.slug}`} className="text-xl font-bold underline">
                    {topic.title}
                  </Link>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {!topic.active && <span className="chip bg-paper">Earlier syllabus</span>}
                  <StatusBadge status={contentStatus(topic)} />
                  <ProgressMark progress={topic.progress} />
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
