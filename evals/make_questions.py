"""Let the local model write questions about random clauses.

These questions are not influenced by our own search word list, so they show whether a search step
really helps. They are noisy: some could be answered by another clause too.
"""

import json
import random
import sys
import time

from claimulator.config import get_settings
from claimulator.knowledge.clauses import Kind
from claimulator.reasoning.runtime import LocalModel
from evals.run import opened

POLICIES = ("arogya_digit", "optima_secure", "care_supreme", "new_india_mediclaim")
SYSTEM = (
    "You are an ordinary person in India with a health insurance policy. You have never read the"
    " policy. Write one short question that you would type to a helper, which the clause answers."
    " Use everyday words. Do not copy special terms, headings or numbers from the clause."
)
SCHEMA = {
    "type": "object",
    "properties": {"question": {"type": "string", "maxLength": 140}},
    "required": ["question"],
    "additionalProperties": False,
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    settings = get_settings()
    model = LocalModel(settings)
    chance = random.Random(11)  # noqa: S311
    out = []
    started = time.time()
    for policy in POLICIES:
        clauses = opened(policy)[0].clauses
        useful = [
            c
            for c in clauses
            if c.kind in (Kind.BENEFIT, Kind.EXCLUSION, Kind.WAITING, Kind.CONDITION)
            and 150 < len(c.text) < 1500
        ]
        for clause in chance.sample(useful, 25):
            reply = model.ask(SYSTEM, f"{clause.heading}\n{clause.text}", SCHEMA, 80)
            question = json.loads(reply.text)["question"]
            out.append(
                {"policy": policy, "ask": question, "clause": clause.heading, "id": clause.id}
            )
    model.stop()
    path = settings.home / "reports" / "model_questions.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(out)} questions in {time.time() - started:.0f} s")
    for item in out[::7]:
        print("-", item["ask"], "|", item["clause"][-70:])


if __name__ == "__main__":
    main()
