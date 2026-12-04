"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import Skeleton from "@/components/Skeleton";
import { getPerformance } from "@/lib/api";
import { parsePerformance } from "@/lib/schema";

function levelOf(row) {
  if (row.answers === 0) return { label: "No answers yet", className: "bg-paper" };
  if (row.is_weak) return { label: "Weak", className: "bg-rose" };
  if (row.is_mastered) return { label: "Mastered", className: "bg-mint" };
  return { label: "Learning", className: "bg-sky" };
}

export default function PerformancePage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let ignore = false;
    (async () => {
      try {
        const parsed = parsePerformance(await getPerformance());
        if (ignore) return;
        if (!parsed.ok) {
          setData(null);
          setError(parsed.error);
        } else {
          setData(parsed.data);
          setError(null);
        }
      } catch (caught) {
        if (ignore) return;
        setData(null);
        setError(caught.message);
      } finally {
        if (!ignore) setLoading(false);
      }
    })();
    return () => {
      ignore = true;
    };
  }, [reloadKey]);

  function retry() {
    setLoading(true);
    setReloadKey((key) => key + 1);
  }

  return (
    <div className="space-y-6">
      <h1 className="text-3xl font-bold">Performance</h1>

      {loading && (
        <div className="space-y-4">
          <Skeleton lines={2} />
          <Skeleton lines={5} />
        </div>
      )}

      {!loading && error && (
        <ErrorMessage title="The scores could not be loaded" message={error} onRetry={retry} />
      )}

      {!loading && !error && data.topics.length === 0 && (
        <div className="card p-6">
          <h2 className="text-xl font-bold">No scores yet</h2>
          <p className="mt-2">Take a test to see how you are doing in each topic.</p>
          <Link href="/tests" className="btn btn-ghost mt-4">
            Go to Tests
          </Link>
        </div>
      )}

      {!loading && !error && data.topics.length > 0 && (
        <>
          <div className="flex flex-wrap gap-3">
            <span className="chip bg-sky">
              {data.topics.length} {data.topics.length === 1 ? "topic" : "topics"}
            </span>
            <span className="chip bg-rose">{data.weak_topics.length} weak</span>
            <span className="chip bg-mint">{data.mastered_topics.length} mastered</span>
          </div>
          <div className="card overflow-x-auto p-5">
            <table className="w-full border-collapse text-left">
              <caption className="sr-only">Score of every topic</caption>
              <thead>
                <tr className="border-b-2 border-ink">
                  <th scope="col" className="py-2 pr-4">
                    Topic
                  </th>
                  <th scope="col" className="py-2 pr-4">
                    Answers
                  </th>
                  <th scope="col" className="py-2 pr-4">
                    Score
                  </th>
                  <th scope="col" className="py-2 pr-4">
                    Level
                  </th>
                  <th scope="col" className="py-2">
                    Next
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.topics.map((row) => {
                  const level = levelOf(row);
                  return (
                    <tr key={row.slug} className="border-b border-ink/30">
                      <th scope="row" className="py-3 pr-4 font-bold">
                        <Link href={`/topic/${row.slug}`} className="underline">
                          {row.title}
                        </Link>
                        {!row.active && <span className="chip ml-2 bg-paper">Earlier syllabus</span>}
                      </th>
                      <td className="py-3 pr-4">{row.answers}</td>
                      <td className="py-3 pr-4">
                        {row.answers > 0 ? `${Math.round(row.score * 100)}%` : "—"}
                      </td>
                      <td className="py-3 pr-4">
                        <span className={`chip ${level.className}`}>{level.label}</span>
                      </td>
                      <td className="py-3">
                        {row.is_weak && (
                          <Link href={`/topic/${row.slug}/remedial`} className="font-bold underline">
                            Remedial notes
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="text-sm">
            A topic is weak after 3 answers with a score under 60%, and mastered after 5 answers
            with a score of 85% or more. Recent answers count more.
          </p>
        </>
      )}
    </div>
  );
}
