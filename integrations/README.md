# Integrations

This directory is the local home for external services used by Yoshino Life.

The service code and model files are intentionally not committed because they
are large and are maintained as external projects.

Expected local directories:

- `gpt_sovits/`: GPT-SoVITS API project used by voice TTS.
- `yuyin/`: local voice package and Vosk model used by ASR/TTS adapters.

The application paths are configured in `src/yoshino_life/config.py`.
