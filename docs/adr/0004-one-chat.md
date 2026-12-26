# ADR 0004: One chat, and text that streams only after its checks

Date: 25 December 2026. Status: accepted.

## Context

Version 1 had a chat beside an overview, a claim form, a schedule form and a proof panel, for one policy
at a time. The owner asked for one thing instead: a chat in which a person adds documents of any kind and
does everything by asking. Replies should also appear smoothly, not after a long wait.

Until now the rule was that no word of the model is shown before the whole answer has passed its checks.

## Decision

1. **One screen.** Overview, comparison, coverage and claims became replies. The forms, the panels and
   their API are gone.
2. **Three ways to answer behind one box.** Fixed rules choose between them:
   - A **question** keeps the format that we measured: evidence first, then a short answer, then a second
     look. It is shown whole, because one sentence can change the meaning of another.
   - A **longer text** comes in parts. Each part names its sentences and is checked by code on its own
     before it is sent. So the first lines appear after a few seconds.
   - A **sum** is planned by the model and calculated by code.
3. **One index for all documents of a chat.** Each clause knows its document.
4. **Answers that code already knows do not go to the model,** such as the overview of a checked policy.
5. **Documents that are no policies** get no insurance rules, no insurance word list and no warning about
   unchecked policies. They are saved only when the person asks for it, and bills never.

## Rejected

- **Streaming raw words and correcting them later.** A person may read a wrong promise before it is gone.
- **Letting the model choose tools in a loop.** On a 4B model each step costs seconds and adds errors.
  Fixed rules choose at once and can be tested.
- **One model prompt for everything.** It would have changed the format whose accuracy we have measured.
- **Tabs or a document viewer beside the chat.** The cut-out of the page gives the proof without leaving
  the thread.

## Consequences

- A summary can lose a line that failed its check. The reply says how many lines were left out.
- The second look covers questions and promises of cover, but not every line of a longer text.
- The router can misread a message. A wrong choice costs quality, not safety, as every way has its checks.
