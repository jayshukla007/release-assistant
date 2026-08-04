# mini-shop

A deliberately small e-commerce API used as the demo target for the Release
Assistant PoC. The seven seeded PRs in `demo/fixtures/` are diffs against this
codebase, each planting a known class of release risk (see `evals/golden.yaml`).

Run it (optional — the assistant analyzes diffs, it does not need the app running):

```bash
pip install fastapi uvicorn
uvicorn app.main:app --reload
```
