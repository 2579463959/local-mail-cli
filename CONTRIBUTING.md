# Contributing

Thanks for helping improve `local-mail-cli`.

## Development setup

Use Python 3.10 or newer.

```powershell
pip install -e ".[test]"
```

## Run tests

```powershell
python -m pytest local_mail/tests -q
```

You can also run the CLI from source without installing it as a command:

```powershell
python -m local_mail --help
```

## Pull requests

Before opening a pull request:

- Run the test suite.
- Do not commit mailbox credentials, logs, downloaded attachments, or local config files.
- Keep examples generic. Use `example.com` addresses and fake credentials in tests.
- Update README, TEST, AI_USAGE, or the skill file when CLI behavior changes.

## Local data

Account configuration is stored in plaintext under `.local-mail-cli` in the user's home directory unless `LOCAL_MAIL_HOME` is set. Do not include real config files in issues, tests, or pull requests.
