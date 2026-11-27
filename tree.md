# Repository tree

- README.md, AGENTS.md, tree.md, changelog.jsonl, caution.jsonl, .gitignore — repository documentation and settings.
- hacs.json — HACS repository metadata.
- custom_components/korean_intent_agent/ — Integration metadata (manifest.json), lifecycle (__init__.py), UI setup (config_flow.py), and Assist agent (conversation.py).
- custom_components/korean_intent_agent/{settings,switch,number,correction}.py — Persisted correction controls and candidate ranking.
- custom_components/korean_intent_agent/fallback.py — Fallback agent eligibility and general question gate.
- tests/ — planned regression and compatibility checks.
