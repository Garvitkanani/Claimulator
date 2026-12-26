<p align="center">
  <img src="docs/images/banner.svg" alt="Claimulator. Run your claim before real life does." width="100%">
</p>

<p align="center">
  <a href="https://github.com/Garvitkanani/Claimulator/actions/workflows/tests.yml"><img src="https://github.com/Garvitkanani/Claimulator/actions/workflows/tests.yml/badge.svg" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.13-3776ab" alt="Python 3.13">
  <img src="https://img.shields.io/badge/runs-100%25%20locally-0d6b43" alt="Runs fully locally">
  <img src="https://img.shields.io/badge/graphics%20memory-4%20GB-7c5300" alt="4 GB of graphics memory">
  <img src="https://img.shields.io/badge/Windows-11-5a657a" alt="Windows 11">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-5a657a" alt="MIT licence"></a>
</p>

Claimulator is a private chat about your own documents. Drop in a health policy, a hospital bill or a contract, and
ask in plain English. It answers with a mark for the page it used, and for Indian health policies it works out what
a claim would pay, in rupees. The language model, the search and your files all stay on your laptop.

<p align="center">
  <img src="docs/images/demo.gif" alt="A policy and a hospital bill are dropped into the chat. The answer shows what the policy pays, step by step, and a click opens the line in the policy." width="820">
</p>
<p align="center"><sub>The real app on a laptop with an RTX 3050. The hospital bill is invented. Reading the 83-page policy is shown faster.</sub></p>

## What makes it different

**The model reads. Code decides.** Language models are good at finding and explaining a clause, and bad at saying
"covered" or getting an amount right. So for the nine checked policies, fixed code gives the verdict and works out the
claim, from rules whose quotes are looked up again in your own file. The model explains the text.

<p align="center">
  <img src="docs/images/how-it-works.svg" alt="Questions about the text go through search, the local model and checks by code. Cover and claim amounts are decided by code alone." width="100%">
</p>

| | |
|---|---|
| **Quotes that cannot be invented** | The model only points to numbered sentences. The quote you see is always the document's own text. |
| **Checks before you read** | Code compares numbers, promises, exceptions and waiting times with those sentences. If a check fails twice, you get the document's own words instead. |
| **A range, not a guess** | When a fact is missing, the claim is worked out for each plausible case. The reply names the reason and asks one question. |
| **Private by design** | No account, no telemetry, no online model. Saved policies are encrypted, and chats and bills are kept in memory only. |

### Every answer shows its proof

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/proof-dark.png">
  <img src="docs/images/proof-light.png" alt="An answer about a rental deposit, with the three highlighted lines of the agreement below it.">
</picture>

### Tell it what happened, in your own words

"SI 5 lakh, dengue, 5 nights, room 6,000 a day, total bill 1,32,000." The model only says which figure is which. Code
checks that, adds up, applies the policy's rules in rupees, and shows you what it read.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/claim-dark.png">
  <img src="docs/images/claim-light.png" alt="A claim told in one sentence, with the lowest and the highest payout and the steps between bill and payout.">
</picture>

### Cover checks name the conditions

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/verdict-dark.png">
  <img src="docs/images/verdict-light.png" alt="The answer It depends, with the conditions for cataract surgery, page marks and one question.">
</picture>

## How accurate is it?

The honest picture. Each test below was written by an agent straight from the policies, and only the first run counts.

| New claims and cover questions, the first seven checked policies | Version before | **This version**, first run |
|---|---|---|
| 35 claims in free words: exact to the rupee, or a range around it | 1 | **18** |
| ... no amount at all | 29 | **5** |
| ... amount too high | 3 | 5 |
| 42 cover questions: right verdict | 3 | **22** |
| ... wrong verdict | 2 | **0** |

| 60 questions about five policies that nobody has checked | Correct | Wrong | No answer |
|---|---|---|---|
| Version before | 28 | 15 | 12 |
| This version, first run | 29 | 18 | 8 |
| This version after corrections, no longer a blind test | 27 | 11 | 16 |

- **It still makes mistakes.** About one in four written answers about an unchecked policy is wrong, and a few promise cover
  that the policy does not give. The app shows a warning next to such answers.
- **Search is not the bottleneck.** More text for the model did not make its answers better. Most mistakes come from a small model
  that passes over a condition it has in front of it.
- **Questions, answers and grades were written by AI** and not checked by an insurance expert.

[docs/evaluation.md](docs/evaluation.md) has the method, every table and the mistakes that are still open.

## Run it

You need Windows 11, 16 GB of memory, about 4 GB of free disk space and [uv](https://docs.astral.sh/uv/). A graphics card
with 4 GB is recommended. Without one it works, but slowly.

```powershell
git clone https://github.com/Garvitkanani/Claimulator.git
cd Claimulator
uv sync
uv run claimulator setup   # downloads the model and runtime once, and checks their hashes
uv run claimulator         # opens the chat in your browser
```

After `setup` the app needs no internet connection. Then try:

- "Will this bill be paid? My cover is 5 lakh and I pay 10% myself."
- "What if the room was 4,000 a day?"
- "Is cataract surgery covered after three years?"
- "Summarise it." and then "Shorter, please."
- "Write an email that asks for a later start date."

Nine policies have checked rules: Arogya Sanjeevani (Go Digit), HDFC ERGO Optima Secure, Care Supreme, New India Mediclaim,
Niva Bupa ReAssure 2.0, Tata AIG Medicare, ABHI Activ One, Bajaj Health Guard and National Mediclaim. The rules belong to one
exact version of each policy. Any other policy or version can be asked about, but it gets no cover verdict.

## Under the hood

Six layers, and each imports only from the ones below it. A test enforces this.

| Layer | What it does | Built with |
|---|---|---|
| [`experience`](src/claimulator/experience) | One chat page, streaming API, highlights on the real page | FastAPI, plain HTML, CSS and JavaScript |
| [`conversation`](src/claimulator/conversation) | Documents of a chat, routing, claims, memory | Fixed rules, no agent loop |
| [`reasoning`](src/claimulator/reasoning) | Answers, checks, verdicts, claim calculator | llama.cpp, Qwen3.5-4B |
| [`retrieval`](src/claimulator/retrieval) | Keyword and meaning search, linked exceptions | SQLite FTS5, granite-embedding on ONNX |
| [`knowledge`](src/claimulator/knowledge) | Clauses, policy terms, checked rule packs | Python and TOML |
| [`documents`](src/claimulator/documents) | PDFs, scans and photos to words with positions | pdfplumber, pypdfium2, RapidOCR |

`storage` keeps saved policies in an encrypted SQLCipher file, whose key is protected by your Windows account.

- [Architecture](docs/architecture.md): how the parts work together, and why
- [Decision records](docs/adr): the options that were measured, and the ones that were rejected
- [Evaluation](docs/evaluation.md): results, method and known mistakes

```powershell
uv run pytest                                             # about 800 tests in half a minute, no model needed
uv run ruff check . ; uv run ruff format --check . ; uv run pyright
uv run python -m evals.fetch_corpus                       # the public policies used for measuring
uv run python -m evals.run words                          # claims in free words, with the model
uv run python -m evals.run answers --split blind_4 --name mine
```

## Please note

Claimulator gives estimates, not guarantees. The insurer decides every claim. It is not medical, legal or financial
advice, and it has no connection to the insurers named here. Word files are not supported yet: save them as PDF first.

## Licence

[MIT](LICENSE). The downloaded models and libraries keep their own licences, and the short policy quotes in the rule packs
and tests belong to their insurers.

<p align="center">Built by <a href="https://github.com/Garvitkanani">Garvitkanani</a></p>
