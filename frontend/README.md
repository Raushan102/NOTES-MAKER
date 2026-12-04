# Notes Maker frontend

The web app for Notes Maker: paste a syllabus, read the notes, watch the animated lesson, take
tests, see your scores and ask Dost.

Built with Next.js 16 (App Router), React 19, Tailwind CSS 4, Framer Motion and Zod.

## Run it

The backend must be running on port 8000 (see `../backend/README.md`).

```bash
cd frontend
npm install
cp .env.local.example .env.local   # then set NEXT_PUBLIC_API_URL
npm run dev                        # http://localhost:3000
```

`NEXT_PUBLIC_API_URL` is the base URL of the backend API:

- `http://localhost:8000/api` when the browser can reach the backend directly.
- `/api` when it cannot, for example behind a remote preview. Next.js then forwards `/api/*` to
  `http://127.0.0.1:8000/api/*` on the server (see `next.config.mjs`).

For a production build: `npm run build`, then `npm start`.

## Pages

| Path                       | What it shows                                                              |
| -------------------------- | -------------------------------------------------------------------------- |
| `/`                        | The syllabus form and the topics it produced                               |
| `/topics`                  | Every topic with its content status and progress                           |
| `/topic/[slug]`            | Notes and the animated lesson of one topic; "Generate with AI"             |
| `/topic/[slug]/remedial`   | Remedial notes with two check questions                                    |
| `/tests`                   | Pick topics, answer the questions, see the marked test                     |
| `/performance`             | Score, answers and level of every topic                                    |
| `/chat`                    | Chat with Dost, the explainer                                              |

## How it is put together

- `lib/api.js`: one function per backend endpoint. JSON requests and server-sent events are read
  here, so errors are turned into messages in one place.
- `lib/schema.js`: Zod schemas for what the backend returns. A response with an unexpected shape
  becomes a message instead of a crash.
- `lib/reasons.js`: plain words for the short reason codes the backend sends when the AI fails.
- `engine/`: the lesson player. It draws only what the lesson steps record: the view (array or
  tree), the variables, the narration and the highlighted code line.
- `components/`: the shared pieces (top bar, error message, progress bar, job progress).

## Checks

```bash
npm run lint
npm run build
```
