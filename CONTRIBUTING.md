# Contributing

Use a Windows environment with Python 3.11+, Node.js for syntax checks and FFmpeg for the audio test. Run these from a checkout in a virtual environment.

```powershell
python -m pip install -e .
python -m unittest discover -s tests -v
Get-ChildItem aistudio_cli\extension\*.js | ForEach-Object { node --check $_.FullName }
```

Run `node tests/worker.cjs` to exercise tab ownership and retry behavior. For an isolated integration test install Playwright in the test environment, set `TEST_CHROMIUM` to a local Chromium or Edge executable and run `python tests/offline_edge.py`. It uses a fresh profile, random pairing material, a local fixture and a separate loopback port.

Tests use temporary data and a simulated extension. No Google login or quota is required. To try a local change manually, set `AISTUDIO_CLI_HOME` to a new private folder outside the checkout. Run `aistudio setup` and load that generated folder in a separate Edge profile. Avoid running two paired extensions at once.

For UI changes include an anonymized label, expected behavior and a regression test where possible. Preserve the journal-before-Run rule. Do not include private prompts, account names, generated media, pairing files or browser dumps in issues or commits. See [security reporting](SECURITY.md).
