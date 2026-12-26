# Architecture

How Claimulator is built and why. The [decision records](adr) hold the measurements behind each choice.

## The central rule

**The language model reads and explains. Code decides and calculates.** Verdicts and claim amounts come from code,
and every number the model writes must stand in the text or be proven by code. A small model reads a single clause well, but it passes over
conditions and gets sums wrong in a convincing way.

Three more rules follow from this:

1. **Unknown stays unknown.** A missing fact gives a range or a question, never a typical value.
2. **Fail closed.** When a list or a number is written in a way the reader does not know, it reports nothing.
3. **Nothing leaves the computer.** Only `claimulator setup` downloads files, and only when a person runs it.

## Six layers

```mermaid
flowchart TB
  E["6 Experience: one chat page, local API, highlighted proof"] --> C
  C["5 Conversation: documents of a chat, routing, claims, memory"] --> R
  R["4 Reasoning: model runtime, answers, checks, sums, verdicts, claims"] --> S
  S["3 Retrieval: keyword and meaning search, clause links, evidence"] --> K
  K["2 Knowledge: clauses, definitions, terms, checked rule packs"] --> D
  D["1 Documents: PDF, scan and photo reading, words with positions"]
```

A layer imports only from the layers below it. A test enforces this. Encrypted storage and evaluation serve all layers.

### 1 Documents
- Digital PDFs, scans and photos all become the same pages of words, each with a box from 0 to 1. Later layers never care
  where a word came from.
- A page with a full-page image is a scan, even if it carries hidden text. That text is discarded and the page is read
  again with OCR, two pages at a time.
- Digits always come from the page and never from a model. A blank table cell never means "no limit".

### 2 Knowledge
- Text is cut at the document's own numbering, and each clause keeps its heading path. Links connect a clause with its
  definitions, numbered references and standard exclusion codes. A missed link hides an exception, which causes the
  most dangerous mistakes.
- Policy facts have a value, a status, a quote and a page. The status can be "not stated" or "conflicting".
- For nine policies the facts are stored in checked rule packs, matched by the policy's official version number (UIN).
  On loading, each quote is looked up again in the person's own file. A quote that is missing switches its fact off.

### 3 Retrieval
1. The model names a few formal words for the question ("filled again" becomes "reinstatement"), and a word list adds others.
2. SQLite FTS5 searches by keyword, and a small embedding model on the processor searches by meaning.
3. The lists are merged by rank: keywords count 1, meaning 0.6, the model's words 0.5.
4. Definitions, exceptions and referenced clauses are added.
5. The best clauses are packed whole into 9,000 characters. Short documents are always given in full.

Rerankers, late interaction and heading vectors were measured and did not earn their place. See
[ADR 0003](adr/0003-retrieval.md).

### 4 Reasoning
- **Runtime:** a pinned `llama-server` runs as its own process on 127.0.0.1 with a random key. Stopping the process is the
  only reliable way to give graphics memory back.
- **Pointing, not copying:** every sentence shown to the model has a number. The model gives numbers first, then says how
  the rule meets the case, and only then answers.
- **Checks by code:** numbers must stand in the cited sentences or be calculated from them. A promise needs a clause that
  gives something. A plain "No" from an exclusion must name its exception, and waiting periods are never turned around.
  After one failed retry the whole text is replaced by the document's own words, because half an answer can mislead.
- **Second look:** the model sees only its answer and the cited clauses, and says whether they agree. It misses many
  mistakes. On 72 unseen questions an earlier version stopped or repaired 6 wrong drafts and hid 4 right ones.
- **Longer texts** arrive in parts, and code checks each part before it is shown. **Sums** are planned by the model and
  calculated by code.
- **Verdict:** "Covered" needs a covering clause, every waiting period and exclusion checked, no open question, and a
  checked policy.
- **Claim calculator:** exact integer paise, one step at a time, each step tied to a clause.

### 5 Conversation
- Fixed rules decide what a message wants: a question, a cover check, a claim, a comparison, a longer text or a sum. An
  agent loop would cost seconds for each step on a small model, and it could not be tested as well.
- **Claims in free words:** code finds every figure of the message, the model gives each one a label from a fixed list, and
  code checks the labels, multiplies and adds up. The person sees what was read. See
  [ADR 0005](adr/0005-reading-what-people-tell.md).
- An illness that our list does not know is looked up in the policy's own waiting list and exclusions. When it stands
  there, the doubt comes before the amount.
- **One document at a time where possible.** When a policy and a contract share a chat, a question that finds its best line in
  the contract gets only the contract. Text from the policy led the small model astray. If nothing is found, all
  documents are searched.
- There is no interview. A claim is answered at once with a range, and then the one question that changes most is asked.
- Memory holds facts, the current case and the last subject, not a growing transcript.

### 6 Experience
- One page without a build step, outside files or web fonts.
- Nothing that the model writes is shown before its checks. An answer comes whole. While the person waits, the page shows
  which passages are being read.
- A page mark opens a cut-out of the real page with the lines highlighted.

## Security and privacy

- **Saved data** lives in a SQLCipher database. Its key is random and protected by the Windows account (DPAPI). Each
  policy has its own content key. This does not protect against malware that runs as the same user.
- **Chats and bills** are kept in memory only.
- **Uploaded files are data.** Text in a document cannot change instructions, rules or verdicts, and the model has no
  tools, files or network.
- **Downloads** are pinned by size and SHA-256.

## Facts about Indian health policies that shaped the design

- Room limits follow at least five different rules, so there is no general formula.
- The order of deductions is usually not written down. Then the calculator shows a range and the reason.
- The same product name can have different rules, so policies are matched by UIN and never by name.
- An optional cover counts only if the policy schedule lists it.
- Digits are grouped as 5,00,000, and one real policy stores ₹ as a backtick through a special font.
