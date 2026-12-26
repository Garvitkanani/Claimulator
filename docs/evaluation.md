# How accurate is it?

Measured on 25 and 26 December 2026 on one Windows laptop with the Qwen3.5-4B model. Every question, every
expected answer and every grade was written and checked by AI, not by an insurance expert.

## The result in short

- **The release bar is not met for written answers.** The bar is no false "Covered" and at most 2%
  wrong policy terms.
- **Claims told in free words work far more often.** Of 35 new claims, 13 got the exact amount and 5 a range around it. The
  version before got 1 and 0. But 5 of the 35 amounts were too high.
- **Coverage verdicts come from code.** On 42 new questions 22 were right, 9 too careful and none wrong. The version before
  had 3 right and 2 wrong. All 194 known scenarios are right too, but some were written from mistakes that we had
  just fixed, so they are a safety net and not an independent measurement.
- **Written answers about policies that nobody has checked did not get better.** In the fourth blind test 29 of 60 were
  correct and 18 wrong, against 28 and 15 before. We took back what had caused this.
- **About one in four of the answers that the app writes about such policies is wrong.** In the first runs of the last two
  blind tests it was 10 of 51 and 18 of 52, together 27%. The app says this next to each one.
- **On long documents that are no policies, 28 of 40 answers were correct and 2 were wrong** (third blind test, not
  repeated since).

## Third upgrade: claims in free words, 26 December 2026

The version before could work out a claim, but it understood few ways to tell one. Agents therefore wrote three sets
of claims and cover questions straight from the seven policies that were checked then, without seeing our code. **Only the first run
of each set counts.** After it we read the set and repaired what we saw, so the later figures show progress and not
accuracy on new messages.

"Exact" means both ends of the payout are right to the rupee. "Around it" is a range that holds the right amount.
"Too high" is the harmful kind.

| Claims, first run | Version | Exact | Around it | Too low | Too high | No amount |
|---|---|---|---|---|---|---|
| Set 3, 35 claims | before | 1 | 0 | 2 | 3 | 29 |
| | **now** | **13** | 5 | 7 | 5 | 5 |

| Cover questions, first run | Version | Right | Careful | Left to the model | False "No" | False "Yes" |
|---|---|---|---|---|---|---|
| Set 3, 42 questions | before | 3 | 6 | 31 | 2 | 0 |
| | **now** | **22** | 9 | 11 | **0** | **0** |

"Careful" means "It depends" where the policy gives a clear yes or no. "Left to the model" means that code gave no
verdict and the question went to the clauses.

The two earlier sets had their first runs on versions in the making. These were clearly worse, and we repaired the reading after each:

| Claims, first run | Version | Exact | Too high | No amount | False "No" on cover |
|---|---|---|---|---|---|
| Set 1, 42 claims, 56 cover questions | before | 3 | 2 | 29 | 2 |
| | in the making, rules alone | 7 | 12 | 13 | 3 |
| Set 2, 35 claims, 49 cover questions | before | 0 | 2 | 30 | 3 |
| | in the making, rules alone | 3 | 7 | 17 | 3 |

- **Half of new claims now get an exact amount or a range around it** (18 of 35). Before, 29 of 35 got none.
- **5 of 35 still promised too much.** A treatment with its own limit (HIFU), a plan with smaller limits (Optima Lite),
  a refill that does not apply to the same illness, and two waiting periods for illnesses that our list did not know. The last kind is
  repaired: such an illness is now looked up in the policy's own lists, and the doubt comes before the amount.
- **The price is that more claims get an answer that can be wrong.** The reply therefore says which figures it read.

After the first run a reviewer attacked the new code with odd messages and found nine serious faults that none of the three
sets had shown. For example, a second claim for another illness kept the accident of the first one, and "no idea about my
deductible" counted as "no deductible". All are repaired and have tests.

All three sets again after these repairs. They are known now:

| Set | Claims | Exact | Around it | Too low | Too high | No amount | Cover right | Careful | Left to the model |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 42 | 25 | 5 | 8 | 2 | 2 | 43 of 56 | 13 | 0 |
| 2 | 35 | 13 | 9 | 7 | 3 | 3 | 24 of 49 | 11 | 14 |
| 3 | 35 | 17 | 6 | 5 | 4 | 3 | 22 of 42 | 9 | 11 |

No run of any version gave a false "Yes" on cover.

## Two more checked policies, 26 December 2026

Bajaj Health Guard and National Mediclaim have checked rule packs now. Both files come from the insurers' own sites. AI wrote each
pack, then went through every exclusion, limit and waiting list again, from the document to the pack. That found one gap: National pays for
mental illness only in a hospital with a department for it. **No blind test covers these two policies yet.** All
figures below come from the same work as the packs, so they show that the packs do what was intended, and not how often they are
right on new messages.

| Check | Result |
|---|---|
| Cover scenarios, expected result written from the policy first | 63 of 63, one of them added after the second reading |
| Claims, expected amount written from the policy first | 9 of 11 exact at once. Now 13 of 13, two of them added with a repair |
| 25 questions from earlier tests, wrong answers | 4 before the packs, 1 now |
| ... withheld | 0 before, 1 now |
| Three sets of claims about the other seven policies, by rules alone | the same as before |

Both claims that were wrong at once promised too much. "My room limit is 5,000 a day" was not read. And for a bill of
₹2,60,000 without parts, the lowest amount left out that all of it could be doctors' fees. A review found the second one, because the expected
amount had the same mistake. The 25 answers were graded
by the AI that wrote the packs, and it knew which version wrote which answer.

What we know is still wrong or missing in these two:

- A fall while climbing as a hobby (National) is paid up to 25% of the sum insured. The app does not dare to say so and shows the
  exclusion for professionals.
- Two answers about National have the right result with a wrong reason. They name a waiting period for treatment at home and for teeth
  after an accident, and the policy has none there.
- The app uses the plan that a person names only for the room limit of Silver. For Gold and Platinum it gives a range or the lower
  limit, and says so.
- The share for treatment in a dearer zone (Health Guard) is named beside the amount and not taken off.

Repaired since, each with a test: "5 days in a 4,500 room" and "room 5,000 x 6" are read as prices for one day, for every policy. An
answer can no longer call the cap of "20%, at most ₹1,00,000" the same as the 20%. A surgeon's fee that the model takes for the
cost of the theatre is put right by code, because National limits doctors' fees on their own.

The question sets `opened` and `blind` hold questions about these two policies. Asking those sets again therefore does not repeat
the figures for unchecked policies that are published below.

## Fourth blind test, 26 December 2026: written answers did not get better

An agent chose five policies of five insurers that nothing here had used, and wrote 60 questions with reference answers
from the text. Nobody opened them before the code was frozen. Both versions then answered each question once, and
two graders read every pair without knowing which version wrote which. They agreed on 103 of 111 grades.

| Five insurers, 60 questions | Correct | Incomplete | Wrong | No answer | False promises |
|---|---|---|---|---|---|
| Before | 28 (26) | 5 (9) | 15 (14) | 12 (11) | 4 (4) |
| Now, as frozen | 29 (28) | 5 (7) | **18 (18)** | 8 (7) | **6 (7)** |

The table shows the first grader, and the second one in brackets.

- **No gain.** Five or six answers became correct and four stopped being so (p = 1.0 and 0.75).
- **More harm.** The new version answered where the old one had only quoted, and it was often wrong there.
- **We had set a rule before the test: if false promises rise, take back what caused it.** This time we did. We found
  three causes in the code of this upgrade. The last two rows are suspects that had not shown a gain:

| Cause | What we did |
|---|---|
| "Yes, SBI General will pay the full ₹60,000": the "Yes" was removed before the check for promises | The check comes first again, and "will pay the full" counts as a promise |
| "No, the wait is 24 months" (it is 12 in this plan) skipped the second look, because a fixed rule had agreed | Only a checked policy can skip it |
| "Our plan is Supreme with 15 lakh" was added to an ambulance bill | A plan "with 15 lakh" is the cover |
| 10,000 characters of evidence, filled up with weaker passages, may give the model more to mix up | Back to 9,000 characters and the eight best clauses |
| Our remarks beside the text of a policy that nobody has checked, and two milder checks | The remarks stay with checked policies, and the checks are strict again |

The two earlier sets show the same pattern. On their 120 known questions a version from the middle of this upgrade had 82 correct
answers against 80, 13 wrong against 9, and 7 without an answer against 14.

Then the corrected version answered the 60 questions again. They are known now, so these are **development figures and no
proof**. The graders saw all versions of an answer beside each other without their names:

| Known now, 60 questions | Correct | Incomplete | Wrong | No answer | False promises |
|---|---|---|---|---|---|
| Before this upgrade | 28 (27) | 3 (8) | 14 (14) | 15 (11) | 4 (4) |
| As frozen for the blind test | 29 (29) | 6 (8) | 17 (16) | 8 (7) | 6 (7) |
| **After the corrections** | 27 (27) | 6 (7) | **11 (11)** | 16 (15) | 4 (4) |

Four small changes followed after this run and are not in the table. One sends a lone ambulance bill to the policy's clauses, because the
calculator had "paid" it in full. We asked that question again: now the model says that the full ₹7,500 is within the limit,
although the limit is ₹5,000. **This false promise is still open.** So written answers about unchecked policies are about where they
were: a few wrong ones less, a few more "I could not say".

### Checked policies: no proven gain in written answers either

The 60 known questions about the four oldest checked policies, before and after this upgrade: 22 answers were the same word for
word. One grader read the other 38 pairs without knowing the version.

| 38 changed answers | Correct | Incomplete | Wrong | No answer | False promises |
|---|---|---|---|---|---|
| Before | 24 | 12 | 2 | 0 | 1 |
| Now | 24 | 9 | 3 | 2 | 1 |

Two of the five weak answers led to a repair afterwards. The remarks that code writes beside the text of a checked policy
(`personal.py`) are part of this version. **Their own effect has not been measured.**

The 48 messages about six short documents that are no policies got the same answers word for word.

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

## Speed and memory

Measured on 26 December 2026 on a quiet laptop with an RTX 3050 (4 GB), after one message to warm up:

| | Before the third upgrade | Now |
|---|---|---|
| 12 questions about policies, typical | 5.8 s | 6.0 s |
| ... slowest | 9.5 s | 9.6 s |
| 10 claims in free words, typical | 9.5 s | **3.4 s** |
| ... slowest | 12.8 s | 7.9 s |
| Memory of the app's own process | 207 MB | 208 MB |
| Memory of the model process | 3.3 GB | 3.3 GB |
| Graphics memory | 3.1 GB | 3.1 GB |

Claims are faster because the version before did not recognise most of them and sent them to the language model as questions.

The rest of this section is from the second upgrade. Both versions answered the same 24 questions about policies on a quiet laptop, twice each. The two runs of a version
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

## Which document a question goes to

A policy and a contract often share a chat. Measured without the model on 26 December 2026, with two policies and five invented
documents:

| | Before | Now |
|---|---|---|
| Questions about the short document that reach it alone | 22 of 74 | **47 of 74** |
| Questions about policies sent to the short document by mistake | 0 of 1,750 | 2 of 1,750 |

The other questions still go to all documents. A question that finds nothing in one document is asked again over all of them. The
rule was tuned on these same questions.

Claims and cover questions never go by the best search result, so that they keep their policy.

## Found by a last look at the running app

No test set had shown these. All are repaired and have tests:

- "What if the room was 4,000 a day?" after a bill of five days counted one day. The model reads such a message, and the days stood
  only in the bill. The app said ₹1,15,900 in place of ₹1,31,100.
- A new claim for another illness took over the days of the last stay. And the number of days, once asked for, was not
  multiplied with the price for one day.
- A page cut-out stayed empty when the page scrolled just after the click.
- The same policy, added twice, was saved twice, and the second copy did not know what the person had said.
- The sum insured was told to the model in a question about a rental contract, and it then found no answer.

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
uv run python -m evals.run words                              # the three sets of claims in free words
uv run python -m evals.run claims
uv run python -m evals.run bills
uv run python -m evals.run terms
uv run python -m evals.run verdicts
uv run python -m evals.run retrieval --split blind_2
uv run python -m evals.run answers --split blind_4 --name mine
uv run python -m evals.run documents --name mine
uv run python -m evals.run sheet before.jsonl after.jsonl
```

`answers` writes everything to `var/reports/`. `sheet` puts two runs side by side without their names. Read
the answers before you quote a number.
