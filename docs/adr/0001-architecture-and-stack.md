# 0001: Architecture and stack

**Status:** accepted, 25 December 2026

## Context

One person, one Windows laptop, private medical and money questions. The target computer has 16 GB of
memory and a 4 GB graphics card. The app must work offline and must never state a false "Covered".

## Options

1. **A general RAG framework** (LangChain, LlamaIndex) with a vector database. Quick to start, but it
   adds hundreds of packages, a server, and hidden prompts that we could not check one by one.
2. **A model that answers and calculates by itself.** Simple, but published tests show 48 to 73%
   correct decisions, and errors look convincing.
3. **Small own modules, with the model limited to reading and explaining.** More code to own, but
   every step can be tested without a model.

## Decision

Option 3, in six layers that import only downwards. Python and FastAPI serve a plain HTML page. One
SQLCipher file holds everything that is saved. One separate process runs the language model.

- **Coverage** is decided by fixed checks over policy terms that were proven in the person's own file.
- **Amounts** are calculated in integer paise. An unknown fact gives a range and not a guess.
- **Answers** are written by the model, but it can only point to numbered sentences of the policy. The
  shown quote is always the document's own text.

## Consequences

- 100+ tests run in seconds without a model or a network.
- A policy without a checked rule pack gets answers and summaries, but never "Covered".
- Each new checked policy needs a hand-made rule pack, which takes careful work.
- PyMuPDF and PyTorch are not used: the first for its licence, the second for its size.
