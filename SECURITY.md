# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Use GitHub's private reporting instead: on the repository page, open the **Security** tab and choose **Report a vulnerability**. Include what you found, how to reproduce it and what you think the impact is. This is a personal project, so reports are handled on a best-effort basis.

## What is in scope

The application code in `src/` and `public/`, the Docker and Compose setup, and the CI workflows.

Findings that are especially welcome: ways around the input limits, SQL injection, path traversal or decompression bombs in uploads, prompt-injection paths that leak data from other documents, cross-site scripting in the UI, and ways to make the container do more than it should.

## Known limits (not vulnerabilities)

This project is a lab and a starting point, not a hardened service. By design it has:

- **No authentication or authorisation.** Anyone who can reach the port can read, add and delete documents and use your model. That is why the Compose file publishes ports on `127.0.0.1` only. Put an authenticating reverse proxy in front before exposing it.
- **No rate limiting and no multi-tenancy.** All documents share one namespace.
- **Prompt-injection mitigation, not prevention.** Retrieved text is fenced in `<context>` tags, every spelling of those tags inside it is escaped and its size is capped, but an LLM can still be talked into following instructions hidden in a document. Treat the contents of your knowledge base as trusted input.
- **Process-wide, in-memory settings** (reranker, backend, KV profile). They are per process and reset on restart.

[docs/using-as-a-template.md](docs/using-as-a-template.md) lists what a production version needs on top of this.

## Supported versions

Only the latest release on `main`.
