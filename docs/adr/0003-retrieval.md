# 0003: Retrieval

**Status:** accepted, 25 December 2026. Revised the same day after a second round of research.

## Decision

- **Two searches, merged by rank.** Keywords (SQLite FTS5) find exact policy terms. A small embedding
  model finds clauses that use other words. The rank constant is 5 and not the usual 60, because our
  lists are short.
- **Keywords count more.** The meaning list has weight 0.6. With equal weights the merge was worse than
  keywords alone on other insurers (81% against 86% in the first eight).
- **The embedding model reads only the text of a clause.** The headings above a clause are the same for
  all its neighbours, so they make the vectors alike. Keyword search still uses the headings.
- **The model is `granite-embedding-small-english-r2`, 8-bit** (Apache-2.0, 54 MB). It replaced the
  multilingual 97M version. It understands English only, which fits "English first". If Hindi or mixed
  questions matter later, compare it with the multilingual model again.
- **A follow-up is searched twice**, with the earlier question and without it, and the scores are added.
  A message counts as a follow-up when it names no subject, or has at most six words and does not start
  like a question. Every other question is read on its own first.
- **Links** add definitions and referenced clauses after the search. The evidence for the model is at
  most 9000 characters of whole clauses. We had cut this to 7000, because nothing was lost on policies we
  knew. On unseen policies the complete evidence then fell from 86 to 82%, so the cut was undone.
- **The word list stays.** It turns everyday words into policy words.
- **The model names policy words first.** Before the search it lists up to a few formal terms for the
  question ("filled again" becomes "reinstatement"). They are a guess, so this third
  list counts 0.5. It costs about 0.4 s. A document that is no policy gets its own prompt, and only when it is too
  long to be shown whole.
- **Laws and contracts are cut into whole sections.** A section stays with its sub-points. Before, a rule and
  its exception could end up in two clauses.
- **No reranker.** Every clause that matters already arrives, and a reranker costs at least 0.1 s.

## Second upgrade, 26 December 2026

Share of questions whose right clause was in the text that the model really saw, read from the recorded
traces. All sets had been read before, so these are development figures.

| Questions | Before | After |
|---|---|---|
| Blind test 2, five insurers | 45 of 51 (88%) | 50 of 54 (93%) |
| Long documents that are no policies, search alone | 89% | 96% |

The number of questions differs a little between the columns, because a reply that comes from code has no search.
Two of the examples in the prompt for the policy words resemble questions of blind test 2. Its gain is therefore
partly a memory of the test.

The third blind test gives the independent figure. There both versions saw the questions for the first time.

| Questions | Before | After |
|---|---|---|
| Six unseen insurers | 39 of 48 (81%) | 43 of 49 (88%) |
| Five unseen long documents | 32 of 34 (94%) | 33 of 34 (97%) |

**Do the search words earn their place in documents that are no policies?** Barely. They brought the right clause for one
more question of 34, and the number of correct answers did not rise. They cost about 0.4 s for each question about a long
document. They stay, because a clause that is missing can never be made up for, but they are the first thing to remove
if speed matters more.

## The independent check

Insurers that nobody had read, both versions frozen before. Test 1 has six of them and 66 questions with a
known clause. Test 2 has five others and 55 questions.

| Version | First | Top 3 | Top 5 | Top 8 | In the evidence |
|---|---|---|---|---|---|
| Test 1, first version | 38% | 67% | 82% | 88% | 83% |
| Test 1, upgrade | 53% | 77% | 85% | 88% | 85% |
| Test 2, first version | 47% | 73% | 82% | 85% | 84% |
| Test 2, upgrade | 51% | 78% | 82% | 87% | 85% |

The right clause comes first more often. The share that reaches the model hardly changed, and that share
decides the answer. The figures below are much higher, because we knew those policies.

## How it was developed

Share of questions whose right clause is among the first 1, 3, 5 and 8 results. AI wrote every question
and every expected clause.

| Version | Four tuned policies, 56 questions | Three other insurers, 36 | Written by a model, 100 |
|---|---|---|---|
| First version | 62 / 89 / 96 / 100 | 47 / 61 / 75 / 81 | 49 / 67 / 72 / 79 (a) |
| Repaired headings | 62 / 93 / 98 / 100 | 50 / 78 / 78 / 86 | 45 / 62 / 71 / 74 |
| Text only, weight 0.6 | 71 / 95 / 98 / 100 | 58 / 81 / 83 / 89 | 43 / 63 / 73 / 82 |
| Small English model | 77 / 98 / 100 / 100 | 61 / 83 / 86 / 94 | 51 / 67 / 74 / 83 |
| New everyday words as well | 77 / 98 / 100 / 100 | 67 / 92 / 94 / 100 | 51 / 68 / 75 / 84 |

(a) Counted in another way than the rows below it, so do not compare this figure with them.

All these policies had been read before, so these are development figures. The last row contains words
that were added after reading the questions they help. The row above it is the honest one. The first
place moves by up to 20 points with the exact weight, so do not advertise it.

Over all 192 questions the small English model moved 16 right clauses to the first place and 4 away from
it (sign test, p = 0.01). Its gain in the first eight is too small to prove.

**Follow-ups.** Searching both ways after every question looked perfect in a search test: the right clause
stayed in for all 92 complete questions. In real conversations it spoiled 7 of 39 answers, because the
model also read the unrelated question. So the app has to tell follow-ups apart:

| Way to decide | Follow-ups found (70) | Full questions taken for follow-ups (99 real ones) |
|---|---|---|
| Ask the model | 41 | 12 of 92 pairs |
| Message names no subject | 6 | 0 |
| No subject, or at most six words that do not start like a question | 59 | 4 |

The last one is in use. The 70 pairs were known when the limit of six words was chosen. When nothing is
found, the question is read again together with the earlier one, and the page says so.

## Second round, 26 December 2026

The question was now whether **every** passage that an answer needs reaches the model, and not only one of them. The
search words of the model were recorded once and reused, so that all variants saw the same input.

| Known questions | Before: any / all passages | Now: any / all | With 10,000 filled characters: any / all |
|---|---|---|---|
| Blind set 1, 66 | 98% / 92% | 98% / 92% | 98% / 94% |
| Blind set 2, 55 | 89% / 75% | 91% / 76% | 91% / 80% |
| Blind set 3, 54 | 87% / 80% | 89% / 81% | 93% / 87% |
| Long documents, 34 | 97% / 97% | 97% / 97% | 97% / 97% |

What stayed:

- **Words that run together are split in the index.** "Ambulanceservice" is also found as "ambulance". Both parts must occur
  on their own in the same document.
- **A question about an amount prefers a clause that holds one.** A clause gets a small bonus (0.025) when it holds a
  figure and a word of the question that at most 12 clauses hold.
- **A table that goes on in the next clause keeps its column titles.** Before, the model saw "NO | NO | Rs 10,000" without
  the names of the plans.

**What was taken back: 10,000 characters, filled with the next clauses by rank.** It had the best figures in the table
above and lost in the only test that counts. Over 180 questions in three sets, graders who did not know the version found
no gain in correct answers. In the set that nobody had read, wrong answers rose from 15 to 18 of 60. Other
changes were in the same version, so this does not prove that the search alone did it. But a step has to earn its place, and
this one did not. Finding the text and answering from it are two things, and the
second one is the bottleneck.

Leaving general words such as "sum insured" out of the search words of the model brought no gain and was not kept.

## Tried and rejected

| Idea | Why not |
|---|---|
| Heading path and introduction in the vector | Lowered the first eight from 82 to 74% on model-written questions |
| Rerankers (ettin 17M, 32M, 68M, MiniLM) | Better on some sets, worse on others, 0.1 to 1.1 s for each question |
| Late interaction (edge ColBERT 32M) | A gain within the noise, for more storage and new code |
| Small windows inside clauses | No gain |
| Merging scores instead of ranks | No better, and it needs scaling |
| Full-precision version of the old model | About equal after the merge, four times the size |
| A stronger meaning list for documents that are no policies | No gain |
| Joining hyphenated words in the keyword index | No gain |
| Evidence of less than 9,000 or of 11,000 characters, with the first way of packing | Fewer complete clauses, or longer waiting without a gain |
| Reading the prompt while the person types | With one word missing, the evidence is the same for only 3% of questions |

A trap for later: the published ONNX files of the ettin rerankers stop before the scoring head. Used as
they are, they return plausible nonsense.

## Sources

- Chunking German Legal Code, arXiv 2605.19806: for lay questions on law, plain subsections beat text with
  a written context prefix.
- StrucChunk, arXiv 2610.26313: cutting at the document's own sections gives most of the gain.
- Indian regulatory documents, arXiv 2609.31660: simple extraction, structure-aware cutting and a small
  embedding model did best.
- RAGFlow (commit 6705cde): vectors count 0.3 by default, and headings are boosted in keyword search only.
- LlamaIndex (commit 84453fa): headings can be hidden from the embedding model but shown to the language
  model.
