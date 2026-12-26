# How accurate is it?

Measured on 25 and 26 December 2026 on one Windows laptop with the Qwen3.5-4B model. Every question, every
expected answer and every grade was written and checked by AI, not by an insurance expert.

## The result in short

- **The release bar is not met for written answers.** The bar is no false "Covered" and at most 2%
  wrong policy terms.
- **Coverage verdicts and claim amounts come from code, not from the model.** All 64 coverage scenarios
  were right and none was a false "Covered". Some of these scenarios were written from mistakes that we
  had just fixed, so this is a safety net and not an independent measurement.
- **On policies that nobody had read, 34 of 60 answers were correct,** 7 were incomplete, 10 were wrong and
  9 gave only the policy's words. The version before had 25, 6, 14 and 15 on the same questions.
- **Of the answers that the app did write about such policies, about one in five was wrong** (10 of 51). The
  app says this next to each such answer.
- **False promises of cover did not get fewer:** 8 in these 60 questions, against 7 before. The bar for this
  is zero. Three of the eight came from our own calculator, which no longer answers such questions. No new policy has
  tested that correction yet.
- **On long documents that are no policies, 28 of 40 answers were correct and 2 were wrong.** The version before
  had 30 and 2. That is no difference beyond chance.

## Third blind test, 26 December 2026

An agent chose six insurers and five long documents that nothing here had used, and wrote 100 questions with
reference answers from the text. Nobody opened them before the code was frozen. Then the
old version and the new one answered each question once. Two graders read every
pair on a sheet that hid which version wrote which answer. They agreed on 106 of 120 grades for the
policies. The table shows the first grader, and the second one in brackets.

| Questions | Version | Correct | Incomplete | Wrong | No answer | False promises |
|---|---|---|---|---|---|---|
| Six insurers, 60 | before | 25 (20) | 6 (8) | 14 (17) | 15 (15) | 7 (7) |
| | **now** | **34 (29)** | 7 (12) | **10 (10)** | **9 (9)** | 8 (9) |
| Long documents, 40 | before | 30 (29) | 4 (5) | 2 (2) | 4 (4) | none |
| | **now** | 28 (28) | 7 (7) | 2 (2) | 3 (3) | none |

- **More correct answers about policies.** 14 questions became correct and 5 stopped being so. An exact paired
  test gives p = 0.06 for both graders, so chance is unlikely but not excluded. Counting correct and
  incomplete together, p is 0.04 for the first grader and 0.007 for the second.
- **Fewer wrong ones.** 6 disappeared and 2 are new (p = 0.29). This alone proves nothing.
- **One of the six insurers was not fully unseen.** The agent that wrote the questions had reported a fault with a
  letterhead in one file, and we repaired it. Without that file it is 27 correct instead of 21, of 50.
- **The rule we had set before the test was: if false promises rise, take back the part that caused it.** They rose
  by one for the first grader (7 to 8) and by two for the second (7 to 9), so the rule applied. We did not follow it to
  the letter. The first suspect was the new second look, and it did agree with both new mistakes. We did not find out
  whether the old one would have stopped them. It stayed, because wrong answers fell from 14 to 10 and because the old
  one had hidden about 8 more right answers on known questions. This is a judgement and not a proof.

What the false promises were, in the new version:

| Question | Cause | State |
|---|---|---|
| Ambulance for ₹2,500, "the policy pays ₹2,500" (limit ₹1,000) | Calculator | Half corrected. One cost under an unchecked policy now goes to its clauses, but the model still misses the limit there |
| Diabetes in the third year, "pays ₹80,000" (half of it) | Calculator | Corrected in the same way, and right now |
| Wheelchair for ₹40,000, "pays ₹10,00,000" | Calculator took the cover for the bill | Corrected |
| Illness in Dubai is "covered" (only with an optional cover) | Model passed over "Applicable only for ProHealth Select (A)" in the heading | Corrected. Code now adds that the schedule must list it |
| Daily cash of ₹6,000 for six days (₹3,000, from day 4) | Model | Open |
| "General ward or semi-private room" (general ward) | Model | Names the general ward in the later run, but nothing was built for it |
| "You pay no share" (25%) | Model read the wrong line of a list | Open |
| Surgeon's fee "will be counted" (half of it) | Model | Open |

After this test we also repaired some rules that had refused right answers. Then the final version answered the same
100 questions again. They are known now, so these are **development figures and no proof**. The author graded the
changed answers and knew the version:

| Questions | Correct | Incomplete | Wrong | No answer | False promises |
|---|---|---|---|---|---|
| Six insurers, 60 | 38 | 7 | 7 | 8 | 5 |
| Long documents, 40 | 30 | 7 | 2 | 1 | none |

All five false promises are from the table above. One of the corrected rules had let a sixth one through: a delivery
"will be paid if you have the Diamond or Platinum plan", although a cover of 10 lakh is the Gold plan. A benefit that
applies "only in" some plans is therefore no promise any more, and that answer is refused again.

## After the change to one chat

The chat was rebuilt for several documents of any kind after the measurements in this file. We asked the 99
questions about known policies again and compared each reply with that of the version before. This comparison
was not blind, because the new layout gives the version away.

| Questions | Same words | Different, equally good | Better | Worse |
|---|---|---|---|---|
| Four checked policies, 60 | 42 | 17 | 1 | 0 |
| Three other insurers, 39 | 33 | 6 | 0 | 0 |

All 64 coverage scenarios are still right, and no new promise of cover appeared. So the tables below still
describe written answers about policies. An earlier run had two worse replies about waiting periods. They were
corrected before this one. The questions of the blind tests were not asked again.

### Documents that are no policies

We wrote six invented documents and 48 messages in eight chats: a tenancy agreement, a job offer, a phone
bill, a hospital bill, a loan letter and a warranty card. The chat was built with the first four in view. The
loan letter and the warranty card were new to it. Every reply was read in full.

| Documents | Messages | Correct | Incomplete or beside the point | Wrong | No answer |
|---|---|---|---|---|---|
| Used while building, first run | 28 | 20 | 3 | 3 | 2 |
| **New, first run** | 20 | 11 | 4 | 2 | 3 |
| All, after the corrections | 48 | 41 | 3 | 2 | 2 |
| All, version of 26 December | 48 | 42 | 4 | 1 | 1 |

The five wrong replies of the first run: a loan was added to its own instalments; the rent was added up
instead of being taken from the salary; a phone bill without its extras left out the tax; and two letters
gave the company's phone number and notice period as the person's own. One mistake remains: the phone bill
without its extras still gets a wrong sum. After the first run these documents count as known, so the last row shows progress and not accuracy on new documents.
The documents are short and clean. The third blind test measures long ones.

## Written answers

The first two rows of this table and the figures about blind tests 1 and 2 describe the version of 25 December.

Each answer was read in full and compared with the policy, without knowing which version wrote it. The
automatic grader only looks for expected words, so its totals are not used here.

| Policies | Questions | Correct | Incomplete | Wrong | No answer | Independent? |
|---|---|---|---|---|---|---|
| Four checked policies | 60 | 54 | 2 | 1 | 3 | No, used for tuning |
| Three other insurers | 39 | 31 | 3 | 4 | 1 | No, known since the first version |
| Blind test 1, six insurers | 72 | 33 | 6 | 11 | 22 | **Yes** |
| Blind test 2, five insurers | 60 | 34 | 4 | 8 | 14 | **Yes**, after the corrections from test 1 |

"Incomplete" means that the main statement is right and a condition is missing or unclear. "No answer"
means that the text failed a check, so the person sees only the policy's words, or that no clause was
found. When the policy really does not answer the question, "I could not find it" counts as correct.

After the blind tests we changed how small sums are checked. The table shows the versions as they were
frozen, without that change. No unseen policy has tested it yet.

With 19 wrong answers in about 90, the true share on unseen policies could plausibly lie between about 14%
and 31%. Questions about the same policy are not independent, so even this range is optimistic.

### Typical mistakes on unseen policies

| Mistake | Solved? |
|---|---|
| "I have had sugar for 6 years" got the 90-day wait for new diabetes instead of 36 months | Yes. This was code, and it now stays silent when it cannot read the whole list |
| Five days of daily cash for five days in hospital, although the first 48 hours are not paid | No |
| A home-care benefit that is only for epidemics was offered to a stroke patient | No |
| The illness abroad was "covered", although the cover is only for treatment planned in India | No |
| An option in the policy (a room limit, a cataract limit) was told as if everybody had it | Partly. Code now recognises more of the usual wordings |
| A definition of maternity expenses was read as a promise to pay them | Yes, a rule in code |
| An undeclared illness was said to be covered after 36 months, "regardless of whether you disclosed it" | No |
| ₹5,000 for a room where 2% of the sum insured is ₹4,000 | Yes, code compares the two figures |

Most of the unsolved ones share a cause: the model has the right clause in view and passes over a condition
in it. The second look by the same model does not catch this reliably.

## Reading the terms of an unchecked policy

Since the change to one chat, only fixed patterns read these terms, and the model no longer does. A limit
that no pattern can read is asked for. What follows is how it was before.

The app read the main terms from a policy without a checked rule pack. Fixed patterns read the waiting
periods. On one of the first six unseen policies they read the list wrongly, because it writes "One year" and
"Two years" in words. This is fixed, and a list with a missing time is now left alone. The model pointed to the
other terms and made real mistakes there. That is why it no longer does.

## Finding the right clause

| | First | Top 3 | Top 5 | Top 8 | Among the text given to the model |
|---|---|---|---|---|---|
| Blind test 1, 66 questions | 53% | 77% | 85% | 88% | 85% |
| Blind test 2, 55 questions | 51% | 78% | 82% | 87% | 85% |

In the third blind test we looked at the text that the model really got for each answer. It held the right clause in
43 of 49 questions about policies (88%), against 39 of 48 (81%) before, and in 33 of 34 about long documents,
against 32 of 34.

The figures on known policies are far higher (up to 100%) and say little. See
[ADR 0003](adr/0003-retrieval.md).

## Speed

Both versions answered the same 24 questions about policies on a quiet laptop, twice each. The two runs of a version
differ by less than 0.05 seconds.

| | Before | Now |
|---|---|---|
| Typical answer | 4.9 s | **6.1 s** |
| Mean | 5.0 s | 5.8 s |
| Slowest tenth starts at | 8.9 s | 7.4 s |
| Questions that needed a second attempt | 5 of 22 | 3 of 22 |

**A typical answer is slower now.** The model first names search words (0.4 s) and then writes how the rule meets
the person's case before it answers (0.7 s). The second look reads whole clauses (0.3 s). This is the price of the
additional correct answers. Fewer second attempts shorten the slow answers among these 24. The first pages appear at
once, because they no longer wait for the search words.

**The slowest answers became slower.** Of the 60 questions about unseen policies, 8 instead of 4 now take more than
10 seconds, and the longest took 41 instead of 25. The longest three ask about an amount (an ambulance, a wheelchair, a
share of the claim). The app first tries to calculate these, and when no plan can be proven, it answers from the clauses
after all. Two of them used to get an instant answer from the claim calculator, and it was wrong.

Eight messages about short documents took 6.2 instead of 4.9 seconds.

## Scans

A 25-page policy was turned into slightly tilted, compressed page photos and read with OCR. This took
113 seconds, and in the finished app about 100. At first one quote was missed, because OCR read "actual" as "actuaí". The quote matcher was then
changed, and on the same scan every quote was found. A second scan, made later, missed one quote of the rule pack,
because OCR read "List-I" as "List-1". That quote is shorter now. This is a check of the fix and not an independent result.

On 26 December the reader was changed to work on two pages at a time. The same kind of scan took 116 instead of
133 seconds, measured on a busy laptop, with half of the processor time and the same text. While a scan is read, the
app needs about 1.5 GB of memory instead of 0.7 GB, and gives it back afterwards.

The file that we had listed as a scanned policy turned out to contain real text. There is therefore no
independent result for a real scan yet.

## What these numbers do not show

- All test policies and documents have now been read. The next measurement needs new ones.
- No person outside this project has tried the app, and no insurer's decision was compared.
- 149 independent cases without an error would be needed to support "2% or less". We have far fewer.

## Repeat it

```powershell
uv run python -m evals.run verdicts
uv run python -m evals.run retrieval --split blind_2
uv run python -m evals.run answers --split blind_2 --name mine
uv run python -m evals.run documents --name mine
uv run python -m evals.run sheet before.jsonl after.jsonl
```

`answers` writes everything to `var/reports/`. `sheet` puts two runs side by side without their names. Read
the answers before you quote a number.
