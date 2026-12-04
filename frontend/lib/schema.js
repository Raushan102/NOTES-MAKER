// Zod schemas for what the backend returns. Every lesson is checked here
// before it is drawn, so an unexpected shape becomes a friendly message
// instead of a crash.

import { z } from "zod";

const scalar = z.union([z.number(), z.string(), z.boolean(), z.null()]);
const index = z.number().int();
const nullableIndex = index.nullable().default(null);

const arrayViewSchema = z.object({
  type: z.literal("array"),
  values: z.array(z.number().int()),
  marks: z.record(z.string(), index).default({}),
  dim: z.array(index).default([]),
  found: nullableIndex,
  swapped: z.tuple([index, index]).nullable().default(null),
  compared: z.tuple([index, index]).nullable().default(null),
  sorted_from: nullableIndex,
});

const treeNodeSchema = z.object({
  id: index,
  value: z.number().int(),
  left: nullableIndex,
  right: nullableIndex,
});

const treeViewSchema = z.object({
  type: z.literal("tree"),
  nodes: z.array(treeNodeSchema).default([]),
  current: nullableIndex,
  visited: z.array(index).default([]),
  inserting: nullableIndex,
  output: z.array(z.number().int()).default([]),
});

export const stepSchema = z.object({
  line: index.min(1),
  vars: z.record(z.string(), z.union([scalar, z.array(scalar)])).default({}),
  view: z.discriminatedUnion("type", [arrayViewSchema, treeViewSchema]),
  fact: z.string().min(1),
  narration: z.string().nullable().default(null),
});

export const lessonSchema = z.object({
  title: z.string().min(1),
  code: z.array(z.string()).min(1),
  steps: z.array(stepSchema).min(1).max(60),
});

const notesSectionSchema = z.object({
  heading: z.string(),
  body: z.string(),
  example: z.string().nullable().default(null),
});

const notesSchema = z.object({
  title: z.string(),
  sections: z.array(notesSectionSchema).min(1),
  key_points: z.array(z.string()).min(1),
});

const questionSchema = z.object({
  stem: z.string(),
  options: z
    .array(
      z.object({
        text: z.string(),
        misunderstanding: z.string().nullable().optional(),
      }),
    )
    .length(4),
  correct_index: index.min(0).max(3),
  explanation: z.string(),
  difficulty: z.enum(["easy", "medium", "hard"]),
});

// The questions of a lesson carry their database id; the check questions of
// remedial notes do not.
const lessonQuestionSchema = questionSchema.extend({ id: index });

export const lessonResponseSchema = z.object({
  topic: z.object({
    slug: z.string(),
    title: z.string(),
    unit_title: z.string().nullable().default(null),
    tracer_key: z.string().nullable().default(null),
  }),
  notes: notesSchema.nullable().default(null),
  lesson: lessonSchema.nullable().default(null),
  questions: z.array(lessonQuestionSchema).default([]),
  content_ids: z
    .object({
      notes: nullableIndex,
      lesson: nullableIndex,
      questions: nullableIndex,
    })
    .default({}),
  status: z.record(z.string(), z.string()).default({}),
  generated_by: z.record(z.string(), z.string().nullable()).default({}),
});

export const UNEXPECTED_LESSON =
  "The lesson data from the server has an unexpected shape, so it was not drawn. " +
  "Try generating the content again.";

// Returns {ok: true, data} or {ok: false, error}. It never throws.
export function parseLessonResponse(raw) {
  const result = lessonResponseSchema.safeParse(raw);
  if (!result.success) return { ok: false, error: UNEXPECTED_LESSON };
  return { ok: true, data: result.data };
}

// --- tests, performance, chat and remedial notes ----------------------------

const topicScoreSchema = z.object({
  slug: z.string(),
  title: z.string(),
  answers: index,
  score: z.number(),
  is_weak: z.boolean(),
  is_mastered: z.boolean(),
});

export const testSchema = z.object({
  id: index,
  topic_slugs: z.array(z.string()),
  questions: z
    .array(
      z.object({
        id: index,
        topic_slug: z.string(),
        topic_title: z.string(),
        stem: z.string(),
        options: z.array(z.string()).length(4),
        difficulty: z.string(),
      }),
    )
    .min(1),
  started_at: z.string(),
});

export const submissionSchema = z.object({
  attempt_id: index,
  score: z.number(),
  correct: index,
  total: index,
  results: z.array(
    z.object({
      question_id: index,
      topic_slug: z.string(),
      chosen_index: index,
      correct_index: index,
      correct: z.boolean(),
      explanation: z.string(),
    }),
  ),
  weak_topics: z.array(z.string()).default([]),
  mastered_topics: z.array(z.string()).default([]),
  performance: z.array(topicScoreSchema).default([]),
  remedial: z.record(z.string(), z.string()).default({}),
  remedial_job_ids: z.record(z.string(), index).default({}),
});

export const performanceSchema = z.object({
  topics: z.array(topicScoreSchema.extend({ active: z.boolean().default(true) })),
  weak_topics: z.array(z.string()).default([]),
  mastered_topics: z.array(z.string()).default([]),
});

export const remedialSchema = z.object({
  id: index,
  topic_slug: z.string(),
  version: index,
  status: z.string(),
  model_used: z.string().nullable().default(null),
  created_at: z.string(),
  notes: z.object({
    title: z.string(),
    sections: z
      .array(
        notesSectionSchema.extend({
          purpose: z.enum(["misconception", "counter_example", "correct_idea"]),
        }),
      )
      .min(3),
    check_questions: z.array(questionSchema).length(2),
  }),
});

export const chatHistorySchema = z.object({
  messages: z.array(
    z.object({
      id: index,
      role: z.enum(["user", "assistant"]),
      text: z.string(),
      topic_slug: z.string().nullable().default(null),
      step: nullableIndex,
      created_at: z.string(),
    }),
  ),
});

const UNEXPECTED_TEST =
  "The test data from the server has an unexpected shape, so it was not shown. " +
  "Start the test again.";
const UNEXPECTED_RESULT =
  "The result data from the server has an unexpected shape, so it was not shown. " +
  "Take the test again.";
const UNEXPECTED_PERFORMANCE =
  "The score data from the server has an unexpected shape, so it was not shown. " +
  "Reload the page to try again.";
const UNEXPECTED_REMEDIAL =
  "The remedial notes from the server have an unexpected shape, so they were not shown.";
const UNEXPECTED_CHAT =
  "The chat history from the server has an unexpected shape, so it was not shown.";

function parse(schema, raw, error) {
  const result = schema.safeParse(raw);
  if (!result.success) return { ok: false, error };
  return { ok: true, data: result.data };
}

export const parseTest = (raw) => parse(testSchema, raw, UNEXPECTED_TEST);
export const parseSubmission = (raw) => parse(submissionSchema, raw, UNEXPECTED_RESULT);
export const parsePerformance = (raw) => parse(performanceSchema, raw, UNEXPECTED_PERFORMANCE);
export const parseRemedial = (raw) => parse(remedialSchema, raw, UNEXPECTED_REMEDIAL);
export const parseChatHistory = (raw) => parse(chatHistorySchema, raw, UNEXPECTED_CHAT);
