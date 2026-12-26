# 0002: Language model and runtime

**Status:** accepted, 25 December 2026

## Context

The model must run on a 4 GB NVIDIA RTX 3050 laptop card, follow a fixed answer format, and read
policy clauses correctly. Vendor scores disagree with each other, so we measured on our own task.

## Runtime

Both official Windows builds of llama.cpp b13368 were tested with Qwen3.5-4B:

| | Vulkan | CUDA |
|---|---|---|
| Reading the prompt, tokens a second | about 1,650 | about 1,980 |
| Writing, tokens a second | 48 | 54 |
| Size on disk | 106 MB | 1,432 MB |
| Works on AMD and Intel cards | yes | no |

**Decision: Vulkan.** It is 12 to 20% slower, 13 times smaller, and works on more computers. The CUDA
option was removed from the code, because one runtime is easier to keep safe than two.

## Model

Same 60 questions about four real policies, same prompts, one run each:

| Model | Right by pattern | Typical time |
|---|---|---|
| **Qwen3.5-4B, Q4_K_M** | 55 of 60 | 3.5 s |
| Qwen3.5-2B, Q4_K_M | 44 of 60 | 1.8 s |

LFM3-1.7B was downloaded but not graded: it is smaller than the 2B, and its licence sets a revenue
limit while the product's business model is still open.

**Decision: Qwen3.5-4B** (Apache-2.0). The 2B stays available through `claimulator setup --small` for
computers without a graphics card.

## Getting reliable answers from a small model

Each step below was added because of a mistake that we saw:

1. **Pointing instead of copying.** Asked to copy quotes, the model changed words, and 10 of 60
   answers had to be withheld. Now it gives sentence numbers.
2. **No "found" flag.** The model read `found: false` as "not covered" and threw away right answers.
3. **Checked facts.** The model said that gloves are not paid, from a list, although an optional
   benefit pays for them.
4. **Limits worked out by code.** For a sum insured of ₹5 lakh the model gave the ₹15,000 cap and not
   the 1% that applies.
5. **A second look** with only the picked sentences. It judged 11 of 12 test cases correctly, among
   them an organ-donor clause that the first pass had read backwards. A small ready-made
   classifier (`guard-small`) was tried for this job and failed on the hard cases.

## Where the time goes

Measured with recorded requests, the same bytes for every setting. Reading costs about 0.7 ms for each
prompt token and writing about 24 ms for each token. No server flag halves the time.

| Setting | Result | Decision |
|---|---|---|
| Two slots, answers in one and reviews in the other (`-np 2 -kvu`) | A retry reads its prompt in 0.7 s instead of 2.6 s. Answers and reviews gain 0.1 to 0.2 s. 65 MB more graphics memory | **Used** |
| CUDA build | 13 to 18% faster, 1.4 GB on disk, NVIDIA only | Rejected again |
| Qwen3.5-4B with its draft head (speculative decoding) | Three of four guesses are right, but an answer takes 4.2 to 5.6 s instead of 3.6 s. The card is the limit | Rejected |
| Guessing by repeated words (n-gram) | 1 of 8 guesses right, no gain | Rejected |
| Larger batches (`-ub 1024`, `2048`), 8-bit cache | Slower, or no gain | Rejected |
| A stricter grammar without line breaks (fewer tokens to write) | 13 of 84 questions got a false "could not find", against 2 with the present format | Rejected |
| Starting the reply for the model | About 0.15 s a call. 3 of 15 answers changed, one for the worse | Not worth it |

**Why two slots matter.** Most layers of Qwen3.5 keep a running state and no history, so the server can go
back only to a saved point. With one slot, the review prompt erased the saved points of the answer prompt,
and nothing was ever reused (llama.cpp b13368, `tools/server/server-context.cpp`).

## Other models that were considered

No independent test shows a better model that fits the card. OCC-RAG-2B (Apache-2.0, November 2026) is
trained by its authors to answer only from given passages, and claims a better score than Qwen3.5-4B. It
has to think first, for about 470 tokens. We have not run it. MiniCPM5-2B is the next candidate for
computers without a graphics card.

**Trial on 26 December 2026.** Two newer models answered questions about unseen policies with our own prompts, on the
same card and the same runtime:

| Model | One answer call | Typical whole answer | Result |
|---|---|---|---|
| Qwen3.5-4B Q4_K_M (in use) | 4.5 s | 6 to 7 s | Kept |
| Nanbeige4.3-3B | 12 s | 23 s | Rejected: slower, and its answers were worse |
| Gemma 4 E4B, 4-bit trained | 15 to 32 s | not finished | Rejected: it does not fit the card with our context |

A newer llama.cpp build (b13718) gave the same 4.54 s for a call and a first start that was 17 s slower, so build b13368
stays. Models above 4 billion parameters do not fit 4 GB with 8,192 tokens of context and were not run.

Five ready-made checkers were tried for the second look (guard-small, LettuceDetect v2, two NLI models and
FactCG). On 84 answers of our model they were close to a coin flip (AUC 0.50 to 0.63). They look for text
that is not in the source. Our mistakes use real policy text and give it to the wrong benefit.

## Consequences

An answer takes about five seconds. Eight thousand tokens of context limit how many clauses the
model can see, so retrieval has to be good.
