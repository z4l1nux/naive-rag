# Mission

## Purpose

naive-rag is a transparent, framework-free RAG lab that runs entirely on your machine, with no paid external API. It serves two audiences equally:

- **People learning RAG.** A complete pipeline in readable code, with no magic: chunking, embeddings, vector search, optional reranking and streamed generation. Clarity and simplicity come before premature optimization.
- **People who want a solid starting point for a real project.** It ships the parts most demos leave out: tests, a hardened container, CI and input limits.

Your documents and questions never leave the machine. The only downloads are models and container images.

## Principles

- **Local-first**: everything runs on your machine. No OpenAI, no per-token costs, no data leaving the environment.
- **Explicit over implicit**: each module does one thing and does it obviously. The code is the documentation.
- **No unnecessary abstractions**: no orchestration frameworks (LangChain, LlamaIndex). The pipeline is visible in `src/rag.py`.
- **Experimental by nature**: it is a lab. New techniques (reranking, KV-cache tuning) arrive as experiments, not product features, and are labelled as experiments.
- **Honest about what is measured**: say what is measured and what is estimated. The KV-cache lab shows a formula, not a measurement, and says so.

## What this project is not

- Not a product for end users.
- Not production-ready as it stands. It is a good foundation, but it has no authentication, no rate limiting and no multi-tenancy (all documents share one namespace). [`docs/using-as-a-template.md`](../docs/using-as-a-template.md) lists what to add before real users depend on it.
- No SLA and no stable API versioning. Support is best effort.

## Educational artifacts

| File | Purpose |
|------|---------|
| `rag.py` (root) | The original script: a minimal RAG with in-memory embeddings |
| `rag.ipynb` | A notebook that walks through it step by step |
| `src/` | The full web application, as a natural extension of the scripts above |
| `docs/learning-path.md` | A guided order for reading the code, with exercises |
