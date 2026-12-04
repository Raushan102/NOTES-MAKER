"use client";

import { useEffect, useRef, useState } from "react";
import ErrorMessage from "@/components/ErrorMessage";
import Skeleton from "@/components/Skeleton";
import { getChatHistory, getTopics, streamChat } from "@/lib/api";
import { reasonText } from "@/lib/reasons";
import { parseChatHistory } from "@/lib/schema";

const MAX_MESSAGE = 1000;

export default function ChatPage() {
  const [messages, setMessages] = useState([]);
  const [topics, setTopics] = useState([]);
  const [topicSlug, setTopicSlug] = useState("");
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [sendError, setSendError] = useState(null);
  const [sending, setSending] = useState(false);
  const streamRef = useRef(null);
  const endRef = useRef(null);

  useEffect(() => {
    let ignore = false;
    (async () => {
      const [history, list] = await Promise.all([
        getChatHistory()
          .then(parseChatHistory)
          .catch((caught) => ({ ok: false, error: caught.message })),
        getTopics(false).catch(() => []),
      ]);
      if (ignore) return;
      if (history.ok) {
        setMessages(history.data.messages);
        setLoadError(null);
      } else {
        setMessages([]);
        setLoadError(history.error);
      }
      setTopics(list);
      setLoading(false);
    })();
    return () => {
      ignore = true;
      if (streamRef.current) streamRef.current.abort();
    };
  }, []);

  // Keep the newest message in view.
  useEffect(() => {
    const node = endRef.current;
    if (node && typeof node.scrollIntoView === "function") node.scrollIntoView({ block: "end" });
  }, [messages]);

  async function send(event) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || sending) return;
    const controller = new AbortController();
    streamRef.current = controller;
    const streamId = `dost-${Date.now()}`;
    let finished = false;
    setDraft("");
    setSendError(null);
    setSending(true);
    setMessages((current) => [
      ...current,
      { id: `you-${Date.now()}`, role: "user", text },
      { id: streamId, role: "assistant", text: "", streaming: true },
    ]);
    const patch = (change) =>
      setMessages((current) =>
        current.map((message) =>
          message.id === streamId ? { ...message, ...change(message) } : message,
        ),
      );
    const removeStream = () =>
      setMessages((current) => current.filter((message) => message.id !== streamId));
    try {
      await streamChat(
        { message: text, topic_slug: topicSlug || null, step: null },
        {
          signal: controller.signal,
          onEvent: ({ event: name, data }) => {
            if (name === "chat.token") {
              patch((message) => ({ text: message.text + (data.token || "") }));
            } else if (name === "chat.done") {
              finished = true;
              patch((message) => ({
                id: data.message_id,
                text: data.reply || message.text,
                streaming: false,
                offline: Boolean(data.offline),
                offline_reason: data.offline_reason || null,
              }));
            } else if (name === "chat.error") {
              finished = true;
              setSendError({
                detail: data.message || "Dost could not answer.",
                reason: data.reason || null,
              });
              removeStream();
            }
          },
        },
      );
      if (!finished && !controller.signal.aborted) {
        setSendError({ detail: "Dost did not finish the answer. Please try again.", reason: null });
        removeStream();
      }
    } catch (caught) {
      if (caught.name !== "AbortError") {
        setSendError({ detail: caught.message, reason: null });
        removeStream();
      }
    } finally {
      setSending(false);
    }
  }

  const errorReason = (error) =>
    error.reason ? `${reasonText(error.reason)} (${error.reason})` : null;

  return (
    <div className="space-y-4">
      <h1 className="text-3xl font-bold">Chat with Dost</h1>

      {loading && <Skeleton lines={5} />}

      {!loading && loadError && (
        <ErrorMessage title="The chat could not be loaded" message={loadError} />
      )}

      {!loading && !loadError && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
          <section className="card flex h-[70vh] min-h-[28rem] flex-col p-5" aria-label="Conversation">
            <div className="flex-1 space-y-3 overflow-y-auto pr-2" aria-live="polite">
              {messages.length === 0 && (
                <p>Ask Dost about a topic. It explains and never gives away a test answer.</p>
              )}
              {messages.map((message) => {
                const mine = message.role === "user";
                return (
                  <div
                    key={message.id}
                    className={`max-w-[85%] rounded-2xl border-2 border-ink p-3 ${
                      mine ? "ml-auto bg-sky" : "bg-cream"
                    }`}
                  >
                    <p className="text-xs font-bold">{mine ? "You" : "Dost"}</p>
                    <p className="whitespace-pre-wrap">
                      {message.text || (message.streaming ? "…" : "")}
                    </p>
                    {message.offline && (
                      <p className="mt-2 text-sm">
                        <span className="chip bg-butter">Offline answer</span>{" "}
                        {reasonText(message.offline_reason)}
                      </p>
                    )}
                  </div>
                );
              })}
              <div ref={endRef} />
            </div>
            {sendError && (
              <div className="mt-3">
                <ErrorMessage
                  title="Dost could not answer"
                  message={sendError.detail}
                  reason={errorReason(sendError)}
                />
              </div>
            )}
            <form onSubmit={send} className="mt-4 flex flex-wrap gap-3">
              <label htmlFor="chat-message" className="sr-only">
                Message
              </label>
              <input
                id="chat-message"
                className="field flex-1"
                value={draft}
                maxLength={MAX_MESSAGE}
                onChange={(event) => setDraft(event.target.value)}
                placeholder="Ask a question"
                disabled={sending}
              />
              <button type="submit" className="btn btn-primary" disabled={sending || draft.trim() === ""}>
                {sending ? "Dost is typing…" : "Send"}
              </button>
            </form>
          </section>

          <aside className="card h-fit p-5">
            <label htmlFor="chat-topic" className="block font-bold">
              Topic (optional)
            </label>
            <select
              id="chat-topic"
              className="field mt-2"
              value={topicSlug}
              onChange={(event) => setTopicSlug(event.target.value)}
            >
              <option value="">No topic</option>
              {topics.map((topic) => (
                <option key={topic.slug} value={topic.slug}>
                  {topic.title}
                </option>
              ))}
            </select>
            <p className="mt-3 text-sm">
              Dost sees the topic you pick, your weak topics and the last messages of this chat.
            </p>
          </aside>
        </div>
      )}
    </div>
  );
}
