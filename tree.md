# Repository tree

- README.md, CHANGELOG.md, AGENTS.md, tree.md, changelog.jsonl, caution.jsonl, .gitignore — repository documentation and settings.
- hacs.json — HACS repository metadata.
- custom_components/smart_intent_agent/ — Integration metadata (manifest.json), lifecycle (__init__.py), UI setup (config_flow.py), and Assist agent (conversation.py).
- custom_components/smart_intent_agent/{settings,correction}.py — Persisted correction options and candidate ranking.
- custom_components/smart_intent_agent/fallback.py — Fallback agent eligibility.
- custom_components/smart_intent_agent/brand/icon.png — Local integration icon for Home Assistant.
- tests/test_correction.py — regression checks for correction candidates and Home Assistant preview validation.
