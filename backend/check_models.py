from app.llm.factory import get_llm

for role in ("notes", "quiz", "review", "chat"):
    try:
        reply = get_llm(role).invoke("Reply with one word: hello")
        print(role, "OK ->", str(reply.content)[:80])
    except Exception as error:
        print(role, "FAILED:", type(error).__name__, str(error)[:400])
