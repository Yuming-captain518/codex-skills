# Security

This repository is an intentionally sanitized export.

- Real API keys, access tokens, refresh tokens, webhooks, Base/document tokens, private group names, account watchlists, and machine-specific absolute paths must not be committed.
- Populated config files are ignored; only `*.example.json` templates are public.
- Before every push, scan the working tree and Git history with Gitleaks and run the repository's privacy-pattern checks.
- If a secret is exposed, revoke it first, then remove it from Git history before publishing again.
