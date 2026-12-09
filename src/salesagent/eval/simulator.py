"""An LLM that plays the retailer from a persona.

It hears only what the agent says aloud (template and LLM text), never the agent's tools,
prompt or state, so it can't "help" the agent. Its replies feed Conversation.handle exactly
as a speech-to-text transcript would.
"""

from __future__ import annotations

import re

from salesagent.agent.llm import LLMClient
from salesagent.eval.personas import LANGUAGE_NAMES, SPEECH, Variant

PROMPT = """You are role-playing a kirana shop owner who has picked up a phone call from an AI ordering \
assistant of their Marico distributor. Your shop is {shop}, {city}.

Your situation and goal on this call:
{persona}

Rules:
- Language: you speak {speech} Keep to it even when the assistant speaks another language; change language only \
if your goal above tells you to.
- Reply with ONE short spoken line, at most 20 words.
- Do things in the order your goal gives, one step per reply; don't jump ahead to a later step.
- Say only what you would say aloud: no stage directions, brackets, quotes or emojis.
- Stay within your goal: never ask for products or quantities it does not mention.
- Answer what the assistant asks. Do not volunteer anything your goal tells you not to.
- If the assistant reads your order back and it matches what you want, say clearly that yes, it should place \
the order. If it does not match, say what is wrong.
- If the assistant asks you something, answer it (a short "no, thank you" is fine); never hang up on a question.
- Reply with exactly END only after the assistant has said goodbye."""

END = "END"


class RetailerSimulator:
    def __init__(self, llm: LLMClient, variant: Variant, *, shop: str, city: str):
        self.llm = llm
        self.script = list(variant.script)
        self.system = PROMPT.format(shop=shop, city=city, persona=variant.persona, speech=SPEECH[variant.language])
        self.messages: list[dict] = []  # from the simulator's side: the agent is "user"
        # The model mirrors the agent's language (pilot: "English" retailers answered the Hindi
        # opening in Hindi), so each agent line it sees carries a reminder the agent never sees.
        # Switching scenarios follow a fixed schedule (variant.language_for_turn).
        self.variant = variant
        self.turn = 0

    def reply(self, agent_said: str) -> str:
        """The retailer's next line, or END."""
        self.turn += 1
        reminder = f"\n\n(Reply in {LANGUAGE_NAMES[self.variant.language_for_turn(self.turn)]}.)"
        self.messages.append({"role": "user", "content": (agent_said or "...") + reminder})
        if self.script:
            line = self.script.pop(0)
        else:
            raw = self.llm.complete([{"role": "system", "content": self.system}] + self.messages, tools=None).text
            line = clean(raw)
        self.messages.append({"role": "assistant", "content": line})
        return line


def clean(text: str) -> str:
    """One spoken line: drop reasoning blocks, stage directions and wrapping quotes."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]|\*[^*]*\*", "", text)
    text = re.sub(r"\s*\bEND\W*$", "", text.strip())  # "Thanks, bye. END": say the words, end next turn
    text = text.strip().strip('"“”\'').strip()
    if not text or re.fullmatch(r"\W*", text):
        return END
    return text.splitlines()[0].strip()
