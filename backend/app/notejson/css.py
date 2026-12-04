"""The one stylesheet every generated note uses.

The AI never writes CSS. Keeping a single stylesheet in code makes every note
look the same and keeps unsafe CSS out of the stored JSON.
"""

FONT_LINK = "https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;700&display=swap"

NOTE_CSS = """
body { margin: 0; background: #f7f0e4; color: #241d18; font: 17px/1.65 'JetBrains Mono', ui-monospace, Menlo, Consolas, monospace; }
.sheet { max-width: 860px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 1.7rem; line-height: 1.25; margin: 0 0 6px; }
h2 { font-size: 1.25rem; margin: 0 0 10px; }
h3 { font-size: 1.05rem; margin: 18px 0 6px; }
.meta { color: #6f675d; font-size: 0.85rem; margin: 0 0 24px; }
.topic-section { background: #fffdf8; border: 2px solid #241d18; border-radius: 14px; box-shadow: 0 4px 0 #241d18; padding: 18px 20px; margin: 0 0 22px; }
.topic-section p { margin: 0 0 10px; }
.example { background: #e3ebfb; border-left: 5px solid #2f5fd0; border-radius: 8px; padding: 10px 14px; margin: 12px 0 4px; }
.key-points li { margin: 4px 0; }
.priority-red { border-left: 8px solid #d23b2c; }
.priority-yellow { border-left: 8px solid #e8a23a; }
.priority-black { border-left: 8px solid #241d18; }
.fig { margin: 12px 0; }
.caption { color: #6f675d; font-size: 0.85rem; margin: 6px 0 0; }
pre.code { background: #241d18; color: #f7f0e4; border-radius: 10px; padding: 14px 16px; overflow-x: auto; font-size: 0.9rem; line-height: 1.5; }
.note { background: #fff0b8; border-radius: 8px; padding: 8px 12px; }
.question { border-top: 1px dashed #bfb4a3; padding: 12px 0; }
.question:first-of-type { border-top: 0; }
.question ol { margin: 6px 0 10px 1.2rem; padding: 0; list-style: upper-alpha; }
details { margin: 6px 0; }
summary { cursor: pointer; font-weight: 700; color: #2f5fd0; }
.answer { background: #dff0e5; border-radius: 8px; padding: 8px 12px; margin: 8px 0 0; }
@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
""".strip()
