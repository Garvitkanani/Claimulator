<p align="center">
  <img src="docs/images/banner.svg" alt="Claimulator. Run your claim before real life does." width="100%">
</p>

<p align="center">
  <a href="https://github.com/Garvitkanani/Claimulator/actions/workflows/tests.yml"><img src="https://github.com/Garvitkanani/Claimulator/actions/workflows/tests.yml/badge.svg" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.13-3776ab" alt="Python 3.13">
  <img src="https://img.shields.io/badge/runs-100%25%20locally-0d6b43" alt="Runs fully locally">
  <img src="https://img.shields.io/badge/graphics%20memory-4%20GB-7c5300" alt="4 GB of graphics memory">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-5a657a" alt="MIT licence"></a>
</p>

**A private RAG chatbot for health policies, hospital bills and contracts.** Drop in a file and ask in plain English.
Every answer points to the line it came from, and for Indian health policies it works out what a claim would pay, in
rupees. The language model, the search and your files all stay on your laptop.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/demo-dark.gif">
    <img src="docs/images/demo-light.gif" alt="A policy and a hospital bill are dropped into the chat. The answer shows what the policy pays, step by step. A click on a page mark opens the line in the policy, and a second question changes the price of the room." width="860">
  </picture>
</p>
<p align="center"><sub>The real app and the real model on a laptop with an RTX 3050. The hospital bill is invented. Waiting times are shortened.</sub></p>

## The problem

A health policy has 20 to 80 pages, and the sentence that decides a claim is often an exception somewhere else. People
find out what they must pay after the hospital has sent the bill. A normal chatbot does not fix this. It sounds sure, it
passes over conditions, and it gets sums wrong. It also wants medical papers uploaded to somebody else's computer.

Claimulator is built around one rule: **the model reads and explains, and code decides and calculates.**

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" alt="Three paths. A file becomes words with positions, linked clauses and a hybrid index in an encrypted store. A question goes through search, evidence, the local model and checks by code to an answer with proof. Cover and claim amounts go through checked rules, a verdict engine and a calculator, all in code." width="100%">
</picture>

## Engineering highlights

| | |
|---|---|
| **Quotes that cannot be invented** | Every sentence in the prompt has a number. The model gives the numbers first and then writes. The quote on the page is always the document's own text. |
| **Checks before anyone reads the answer** | Code compares numbers, promises, exceptions and waiting times with the cited sentences. After one failed retry the reader gets the document's own words. |
| **Retrieval that follows exceptions** | Keyword search and embeddings are merged by weighted rank. Links between clauses then add the definitions and exclusions that a search for similar text would miss. |
| **Money without a language model** | Claims are worked out in whole paise, one step at a time, with a clause behind each step. A missing fact gives a range and one question, never a guess. |
| **4 GB of graphics memory** | A 4-billion-parameter model runs in a pinned `llama.cpp` process. Embeddings and OCR run on the processor. A typical answer takes about 6 seconds. |
| **Private by design** | No account, no telemetry and no online model. Saved files are encrypted with SQLCipher, and chats and bills live in memory only. |
| **Measured, not assumed** | Four blind tests on policies that nobody had read. Rerankers, late interaction, bigger prompts and two other models were tried and [rejected with numbers](docs/adr). |

<table>
<tr>
<td width="50%" valign="top">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/verdict-dark.png">
  <img src="docs/images/verdict-light.png" alt="The answer It depends, with the conditions for cataract surgery and a page mark behind each one.">
</picture>
<p align="center"><b>Cover checks name their conditions.</b><br>Code decides, and each condition has its page.</p>
</td>
<td width="50%" valign="top">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/proof-dark.png">
  <img src="docs/images/proof-light.png" alt="An answer about a late fee in a rental agreement, with the cut-out of the page and the highlighted line.">
</picture>
<p align="center"><b>It reads other documents too.</b><br>A page mark opens the real page with the line marked.</p>
</td>
</tr>
</table>

## How accurate is it?

Each test was written straight from the policies, without seeing the code. Only the first run counts.

| New claims and cover questions, checked policies | Version before | First run |
|---|---|---|
| 35 claims in free words: exact to the rupee, or a range around it | 1 | **18** |
| ... amount too high | 3 | 5 |
| 42 cover questions: right verdict | 3 | **22** |
| ... wrong verdict | 2 | **0** |

| 60 questions about five policies without checked rules | Correct | Wrong | No answer |
|---|---|---|---|
| First run | 29 | 18 | 8 |
| After corrections, no longer a blind test | 27 | 11 | 16 |

The other answers were right but incomplete.

- **It still makes mistakes.** About one in four written answers about an unchecked policy is wrong, and a few promise cover
  that the policy does not give. The app shows a warning beside each one.
- **Search is not the bottleneck.** Better search did not make the answers better. Most mistakes come from a small model that
  passes over a condition in front of it. That is why verdicts and amounts belong to code.
- **Questions, answers and grades were written by AI** and not checked by an insurance expert.

[docs/evaluation.md](docs/evaluation.md) has the method, every table and the mistakes that are still open.

## Run it

You need Windows 11, 16 GB of memory, about 4 GB of free disk space and [uv](https://docs.astral.sh/uv/). A graphics card
with 4 GB is recommended. Without one it works, but slowly.

```powershell
git clone https://github.com/Garvitkanani/Claimulator.git
cd Claimulator
uv sync
uv run claimulator setup   # downloads the model and runtime once (about 3 GB) and checks their hashes
uv run claimulator         # opens the chat in your browser
```

After `setup` the app needs no internet connection. `uv run claimulator doctor` checks the installation, and
[.env.example](.env.example) lists the optional settings. Then try:

- "Will this bill be paid? My cover is 5 lakh and I pay 10% myself."
- "What if the room was 4,000 a day?"
- "Is cataract surgery covered after three years?"
- "Summarise it." and then "Shorter, please."

**Checked policies:** Arogya Sanjeevani (Go Digit), HDFC ERGO Optima Secure, Care Supreme, New India Mediclaim, Niva Bupa
ReAssure 2.0, Tata AIG Medicare, ABHI Activ One, Bajaj Health Guard and National Mediclaim. The rules belong to one exact
version of each policy. You can ask about any other policy or version too, but it gets no cover verdict.

## Tech stack

Six layers, and each imports only from the ones below it. A test enforces this.

| Layer | What it does | Built with |
|---|---|---|
| [`experience`](src/claimulator/experience) | One chat page, streaming API, highlights on the real page | FastAPI, plain HTML, CSS and JavaScript |
| [`conversation`](src/claimulator/conversation) | Documents of a chat, routing, claims, memory | Fixed rules, structured model output |
| [`reasoning`](src/claimulator/reasoning) | Answers, checks, verdicts, claim calculator | llama.cpp, Qwen3.5-4B, JSON schemas |
| [`retrieval`](src/claimulator/retrieval) | Hybrid search, rank fusion, linked exceptions | SQLite FTS5, granite-embedding, ONNX Runtime |
| [`knowledge`](src/claimulator/knowledge) | Clauses, policy terms, checked rule packs | Python, TOML |
| [`documents`](src/claimulator/documents) | PDFs, scans and photos to words with positions | pdfplumber, pypdfium2, RapidOCR |

`storage` keeps saved files in an encrypted SQLCipher database, whose key is protected by your Windows account.

```powershell
uv run pytest                                        # about 850 tests in half a minute, no model needed
uv run ruff check . ; uv run ruff format --check . ; uv run pyright
uv run python -m evals.fetch_corpus                  # the public policies used for measuring
uv run python -m evals.run claims                    # claims with an amount worked out by hand
uv run python -m evals.run answers --split opened --name mine
```

- [Architecture](docs/architecture.md): how the parts work together, and why
- [Decision records](docs/adr): the options that were measured, and the ones that were rejected
- [Evaluation](docs/evaluation.md): results, method and known mistakes

## Please note

Claimulator gives estimates, not guarantees. The insurer decides every claim. It is not medical, legal or financial
advice, and it has no connection to the insurers named here. Word files are not supported yet: save them as PDF first.

## Licence

[MIT](LICENSE). The downloaded models and libraries keep their own licences, and the short policy quotes in the rule packs
and tests belong to their insurers.

<p align="center">Built by <a href="https://github.com/Garvitkanani">Garvitkanani</a></p>
