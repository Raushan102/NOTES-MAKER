"use client";

import { useEffect, useRef, useState } from "react";
import ErrorMessage from "./ErrorMessage";
import ProgressBar from "./ProgressBar";
import { getJob, streamJobEvents } from "@/lib/api";
import { reasonText } from "@/lib/reasons";

function stageText(stage) {
  if (!stage) return "Working";
  return stage.charAt(0).toUpperCase() + stage.slice(1);
}

// Follows one background job. While it runs it shows a progress bar. When it
// succeeds it calls onDone; when it fails it shows why.
export default function JobProgress({ jobId, label = "Working", onDone }) {
  const [job, setJob] = useState({ status: "queued", stage: "queued", percent: 0 });
  const [failure, setFailure] = useState(null);
  const doneRef = useRef(onDone);

  useEffect(() => {
    doneRef.current = onDone;
  }, [onDone]);

  useEffect(() => {
    let ignore = false;
    const controller = new AbortController();
    (async () => {
      try {
        await streamJobEvents(jobId, {
          signal: controller.signal,
          onEvent: ({ data }) => {
            if (!ignore) setJob(data);
          },
        });
        if (ignore || controller.signal.aborted) return;
        // The last event says how the job ended; the job itself has the reason.
        const final = await getJob(jobId);
        if (ignore) return;
        if (final.status === "done") {
          if (doneRef.current) doneRef.current(final);
        } else if (final.status === "failed") {
          const result = final.result || {};
          setFailure({
            detail: result.detail || final.error || "The job failed.",
            reason: result.message || null,
          });
        } else {
          setJob({ status: final.status, stage: final.stage, percent: final.progress });
        }
      } catch (caught) {
        if (!ignore && caught.name !== "AbortError") {
          setFailure({ detail: caught.message, reason: null });
        }
      }
    })();
    return () => {
      ignore = true;
      controller.abort();
    };
  }, [jobId]);

  if (failure) {
    const reason = failure.reason ? `${reasonText(failure.reason)} (${failure.reason})` : null;
    return <ErrorMessage title="This did not work" message={failure.detail} reason={reason} />;
  }
  if (job.status === "done") return null;
  return <ProgressBar percent={job.percent} label={`${label}: ${stageText(job.stage)}`} />;
}
