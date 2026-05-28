# Test Plan

Run the harness tests:

```powershell
python -m pytest local_mail/tests -q
```

Install and verify the command:

```powershell
pip install -e ".[test]"
local-mail-cli --help
```

The automated tests use fake IMAP and SMTP backends. Real mailbox validation is manual:

```powershell
local-mail-cli account add --name work
local-mail-cli account test --account work
local-mail-cli folder list --account work
```
