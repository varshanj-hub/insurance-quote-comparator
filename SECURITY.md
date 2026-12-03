# Security

- **Report vulnerabilities** privately to the maintainer; do not open public issues for security problems.
- **Secrets** live only in `.env` / CI secrets. `.env` is git-ignored and excluded from Docker images.
- **Client data:** the Gemini free tier may use submitted data to improve Google's products. Use it only with the
  bundled synthetic quotes. Real client quotations require a paid tier with no-training terms or a private model.
- **Prompt injection:** hidden (white/tiny) PDF text is removed before any LLM call and raised as a critical flag;
  instruction-like text is flagged; all quote text is passed to the LLM as delimited data.
- **Demo identity** (X-User / X-Role headers) is not authentication. Put SSO / an identity-aware proxy in front of
  any real deployment; the production compose file adds HTTPS + basic auth via Caddy.
