# Contributing

Thanks for helping improve this project.

## Ground rules

1. **Do not commit personal paths.** Use `%USERPROFILE%`, environment variables or
   auto-detection. CI rejects `Users\\<name>` patterns.
2. **Do not commit photos or `state/`.** The `.gitignore` covers them, keep it that way.
3. **DPP automation is fragile.** If you change `scripts/dpp.py`, run
   `python scripts/workflow.py doctor` first and paste the measured log in the PR.
4. **Report numbers, not adjectives.** This project documents measured timings;
   PRs claiming "faster" need the before/after numbers.

## Development setup

```powershell
pip install pillow numpy
python scripts/workflow.py doctor     # checks DPP / Ollama / paths
python scripts/workflow.py plan       # read-only, never touches files
```

## Pull request checklist

- [ ] `python -m compileall -q scripts photoshelf` passes
- [ ] no local absolute paths introduced
- [ ] README/docs updated if behaviour changed
- [ ] measured timings included for performance claims
