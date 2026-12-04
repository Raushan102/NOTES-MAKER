# Note JSON (version 2)

Every generated note, remedial note and question bank is served as one JSON
document. A document is a page stored as data, in the same version 2 format as
the MCA notes repository (`docs/note-format.md` there).

```json
{
  "version": 2,
  "title": "Binary Search",
  "links": ["https://fonts.googleapis.com/css2?family=JetBrains+Mono..."],
  "css": "body { ... }",
  "topics": [{ "id": "topic1-start", "title": "What binary search does", "priority": "black" }],
  "body": [{ "comment": "NOTE binary-search" }, { "tag": "main", "attrs": { "class": "sheet" }, "children": ["..."] }]
}
```

## Fields

| Field | Meaning |
| --- | --- |
| `version` | Always `2`. |
| `title` | Page title. |
| `links` | `https` stylesheet links (fonts). |
| `css` | One shared stylesheet, written in code (`app/notejson/css.py`). The AI never writes CSS. |
| `topics` | The list of sections. Each `id` is the `id` of an element in the body. `priority` is `red`, `yellow`, `black` or `mixed`. |
| `body` | A list of nodes. |

## Nodes

| Node | Shape |
| --- | --- |
| Text | A plain string. Always plain text, never markup. |
| Element | `{ "tag": "p", "attrs": { "class": "x" }, "text": "..." }` or `"children": [ ... ]` (text or children, not both). |
| Comment | `{ "comment": "..." }` |
| Animation (new) | `{ "animation": { "slug": "binary-search", "title": "...", "steps": 16 }, "fallback": { ...element... } }` |
| SVG | `{ "svg": "<svg>...</svg>" }`. Not produced by this backend and rejected by the verifier. |

The animation node is the one addition to the MCA format. A reader that knows it
renders the `LessonPlayer` for `slug` (the lesson comes from
`GET /api/topics/{slug}/lesson`). Any other reader shows the `fallback`, in the
same way an image shows its fallback.

## Priority

The MCA notes use the colours for exam importance. Here they follow the
student's level in a topic:

| Colour | Level |
| --- | --- |
| `red` | weak |
| `yellow` | still learning |
| `black` | new or mastered |

Remedial notes are always `red`.

## Safety rules (checked by `verify_note`)

- Only these tags: `main section div span p h1 h2 h3 h4 ul ol li strong em code pre br hr table thead tbody tr th td details summary a img`.
- Only these attributes: `class id colspan rowspan href src alt open`. No `style`, no `on...` handlers.
- `href` and `src` must start with `https://`.
- No `svg` nodes, no `script` or `style` elements.
- CSS may not contain `@import`, `javascript:`, `expression(` or `</style`.
- Every topic `id` must exist in the body, and ids are unique.
- Text from the AI is always stored as a text node, so `<script>` in a note is shown as visible text.

A reader must still render text nodes as text (never as HTML) and should apply
the stylesheet inside its own scope.

## Endpoints

| Endpoint | Returns |
| --- | --- |
| `GET /api/topics/{slug}/note` | The notes of a topic, with the animation, the code and practice questions. |
| `GET /api/topics/{slug}/question-bank` | Every question of the topic, grouped by difficulty, answers under "Show answer". |
| `GET /api/topics/{slug}/remedial/note` | The focused notes for a weak topic. |

All three return 404 when the content does not exist yet.
