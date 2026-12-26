# ADR 0005: The model labels the figures of a message, and code does the rest

Date: 26 December 2026. State: accepted.

## The problem

A claim starts with a sentence such as "SI 10L, 14 months old, bill 1,45,000 with 6,000 for gloves, 5 nights".
Fixed rules read such sentences. They were tuned on messages that we had written ourselves, and they looked
good: 57 of 60 known bills were added up right.

Then an agent wrote 42 claims straight from the seven checked policies, without seeing our code. The rules got 7 of
them exactly right. We repaired what we saw, and the same rules then got 24 of the 42. A second set of 35 new claims
showed that this was mostly memory: 3 were exactly right. People can say the same thing in more ways than a list of
patterns can hold.

## The decision

Code finds every figure in the message and numbers it. The model gives each figure one label from a fixed list, such as
`sum_insured`, `whole_bill`, `room_for_one_day` or `time_with_the_policy`. It also names the illness in plain words. Then
code takes over: it checks the labels against the wording, multiplies, adds up and decides.

- **The model cannot invent, change or skip an amount.** The output has one place for each figure, and the values come
  from the message.
- **A label is offered only when a word for it stands in the message.** "45k" cannot become a deductible that nobody
  spoke of, and a sum insured must be a round amount.
- **Code checks each label.** "40% burns" is no co-payment, "not 4,800" is taken back, and the first of several charges
  is no total.
- **The rules still read what is said in plain words**, such as "no co-pay" or "I never had this before". The model guessed
  "no" there when nothing was said.
- **The person sees what was read**, with the words "Tell me if something is wrong".
- **Without the model, or when its reply cannot be used, the rules read the message alone.**

This keeps the central rule: the model reads, and code decides and calculates.

## Measured

Each set was written by an agent from the policy texts alone. The first run counts. "Exact" means both ends of the
amount are right to the rupee. "Around it" is a range that holds the right amount.

| Third set, 35 claims, first run | Exact | Around it | Too low | Too high | No amount |
|---|---|---|---|---|---|
| Version before this upgrade, rules | 1 | 0 | 2 | 3 | 29 |
| New rules alone | 10 | 3 | 8 | 5 | 9 |
| **New rules and the model** | **13** | 5 | 7 | 5 | 5 |

Reading a message takes about 2 to 3 seconds on an RTX 3050. A claim that the
rules understood had needed no model before, and it is that much slower now. A claim that they did not understand went to the language model as a
question, which took longer and gave no amount. Questions without a figure do not pay it, unless they ask for cover of something that our list of treatments does not
know.

## Rejected

- **More patterns.** They helped on the sets that we had read, and little on the next one.
- **Letting the model return the amounts.** It would then be possible to write a wrong digit, and no check could tell.
- **Letting the model say whether an illness was there before.** It answered "no" when the message said nothing.
