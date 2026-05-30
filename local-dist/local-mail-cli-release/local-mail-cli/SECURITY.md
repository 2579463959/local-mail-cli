# Security Policy

`local-mail-cli` works with email accounts, local mailbox configuration, message bodies, and attachments. Treat all of those as sensitive.

## Supported versions

This project is currently pre-1.0. Security fixes are handled on the latest public version.

## Reporting a vulnerability

Please do not open a public issue containing:

- Real mailbox passwords or app passwords
- Real email account configuration
- Message contents or attachments
- Private server names, IP addresses, or logs

If you find a security issue, report it privately to the project maintainer. If no private contact is listed on the repository, open a public issue with only a high-level description and ask for a private reporting channel.

## Known security model

- Account configuration is stored locally in plaintext.
- Use an app-specific mailbox password when your provider supports it.
- Drafts and downloaded attachments are local files and may contain sensitive data.
- `send-draft` requires `--yes`.
- `delete` moves messages to trash and requires `--yes`.
