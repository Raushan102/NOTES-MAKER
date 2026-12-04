// One function per backend endpoint. Every call goes through request() (JSON)
// or stream() (server-sent events), so error handling lives in one place.

export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

const BACKEND_DOWN =
  "The backend is not reachable. Start it from the backend folder with: " +
  "uvicorn app.main:app --reload --port 8000";

export class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

// The backend answers errors with {"detail": "...", "code": "..."}; show the detail.
function detailText(body, status) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
  }
  return `The request failed with status ${status}.`;
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(BACKEND_DOWN, 0, "backend_down");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(detailText(body, response.status), response.status, (body && body.code) || "error");
  }
  return response.json();
}

const get = (path) => request(path);
const post = (path, body) =>
  request(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });

// --- server-sent events -----------------------------------------------------

function parseEvent(block) {
  let name = "message";
  const data = [];
  for (const rawLine of block.split("\n")) {
    const line = rawLine.replace(/\r$/, "");
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (data.length === 0) return null;
  try {
    return { event: name, data: JSON.parse(data.join("\n")) };
  } catch {
    return null; // a comment or a keep-alive line
  }
}

async function readEvents(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end = buffer.indexOf("\n\n");
    while (end !== -1) {
      const event = parseEvent(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      if (event) onEvent(event);
      end = buffer.indexOf("\n\n");
    }
  }
  const last = parseEvent(buffer);
  if (last) onEvent(last);
}

// Reads a stream of server-sent events with fetch and the stream reader.
// onEvent receives {event, data} for every event. An aborted signal ends it quietly.
async function stream(path, options, { onEvent, signal } = {}) {
  let response;
  try {
    response = await fetch(`${API_URL}${path}`, { ...options, signal, cache: "no-store" });
  } catch (error) {
    if (error.name === "AbortError") return;
    throw new ApiError(BACKEND_DOWN, 0, "backend_down");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(detailText(body, response.status), response.status, (body && body.code) || "error");
  }
  if (!response.body) throw new ApiError("The server did not send a stream.", 0, "no_stream");
  try {
    await readEvents(response, onEvent);
  } catch (error) {
    if (error.name === "AbortError") return;
    throw new ApiError("The connection to the server was interrupted.", 0, "stream_broken");
  }
}

export function streamPost(path, body, handlers) {
  return stream(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, handlers);
}

// --- endpoints --------------------------------------------------------------

export const getHealth = () => get("/health");
export const runAiCheck = () => post("/health/ai-check");

export const postSyllabus = ({ text, deadline = null, hours_per_week = null }) =>
  post("/syllabus", { text, deadline, hours_per_week });

export const getTopics = (includeInactive = false) =>
  get(includeInactive ? "/topics?include_inactive=true" : "/topics");
export const getTopic = (slug) => get(`/topics/${encodeURIComponent(slug)}`);
export const generateTopic = (slug, force = false) =>
  post(`/topics/${encodeURIComponent(slug)}/generate`, { force });
export const getLesson = (slug) => get(`/topics/${encodeURIComponent(slug)}/lesson`);
export const getRemedial = (slug) => get(`/topics/${encodeURIComponent(slug)}/remedial`);

export const createTest = (topicSlugs) => post("/tests", { topic_slugs: topicSlugs });
export const submitAnswers = (attemptId, answers) =>
  post(`/tests/${attemptId}/answers`, { answers });
export const getPerformance = () => get("/performance");

export const getChatHistory = () => get("/chat/history");
export const streamChat = (payload, handlers) => streamPost("/chat", payload, handlers);

export const getJob = (jobId) => get(`/jobs/${jobId}`);
export const streamJobEvents = (jobId, handlers) => stream(`/jobs/${jobId}/events`, {}, handlers);

export const reportMistake = (contentId, comment) =>
  post(`/content/${contentId}/report`, { comment });
export const revertContent = (contentId) => post(`/content/${contentId}/revert`);
