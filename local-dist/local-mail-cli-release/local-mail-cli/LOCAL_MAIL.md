# local-mail-cli

This project provides a standalone IMAP/SMTP mail CLI for AI-assisted local mail workflows.

Configure accounts with `local-mail-cli account add`, then use `mail search`, `mail show`, `attachment download`, `mail compose`, and `mail send-draft`.

Safety rules:

- passwords are stored in plaintext under `%USERPROFILE%\.local-mail-cli\config.json`
- outgoing mail and forwards are drafted first
- review drafts with `draft show` before sending
- `send-draft` requires `--yes`
- delete-to-trash requires `--yes`
- permanent delete, when used, also requires `--yes`
- attachment downloads are explicit
