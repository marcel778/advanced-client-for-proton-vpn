# Contributing

Thanks for helping. Bug reports, ideas, translations and code are all welcome.

## Before you start

- For anything bigger than a small fix, open an issue first so we can agree on the approach.
- This is an unofficial client. Problems with your Proton account, servers or billing belong
  to [Proton support](https://proton.me/support), not here.

## Set up

Follow the installation steps in the [README](README.md#installation). Most work needs no
VPN connection at all:

```sh
./run.sh --demo --debug
```

Demo mode uses made-up servers and never touches the network or your Proton account.

## Tests

```sh
.venv/bin/python -m unittest
```

The tests in `tests/` use the standard library's `unittest` and run without a screen, a VPN
connection or a Proton account. Run them before a pull request, and add a test when you fix
a bug. Never add tests that connect a real VPN or use real account data: they would switch
the tester's connection and could leak an IP address or a user name into the repository.

## Guidelines

- **Keep it small.** One topic per pull request.
- **Python**: standard library first; no new dependencies without a good reason.
- **Texts**: source texts are German, marked with `qsTr("…")` in QML and `tr("…")` / `N_("…")`
  in Python. Run `tools/i18n_extract.py`, fill in English, French and Spanish, and check
  with `tools/i18n_extract.py --check`. If you only speak one of the languages, say so in the
  pull request and someone will help.
- **Screenshots**: if your change is visible, add a demo scenario step in
  `tools/screenshot.py` and attach the result to the pull request. Never post screenshots of
  a real connection: they show your IP address and account.
- **Privacy**: the app sends nothing anywhere unless the user asks for it. Keep it that way,
  and list any new network access in the README's privacy table.
- **License**: by contributing you agree that your contribution is licensed under the
  GPL-3.0-or-later, like the rest of the project. New files start with:

  ```
  # SPDX-FileCopyrightText: 2026 marcel778 and contributors
  # SPDX-License-Identifier: GPL-3.0-or-later
  ```

## Translations

New languages are welcome. Copy `tunnel/i18n/en.json` to `tunnel/i18n/<code>.json`, add the
language to `LANGUAGES` and its locale (for dates and numbers) to `LOCALES` in
`tunnel/i18n.py`, translate, and check with `tools/i18n_extract.py --check`. The extractor
takes the list of languages from `LANGUAGES`.
