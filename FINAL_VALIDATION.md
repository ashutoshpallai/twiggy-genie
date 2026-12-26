# Final validation update

This update contains only app/agent.py, scripts/eval.py, scripts/check_agent.py, README.md, eval_results_offline.json and this guide. It does not alter the production database, the environment variables, the workflow, the deployed service or your existing eval_results.json. Back up any local changes to these selected files before overwriting. The README is based on the previously delivered source plus the production measurements reported on 26 Dec; merge any personal edits/AI usage notes rather than losing them.

## Before deployment

Run from your existing activated Windows PowerShell virtual environment:
```powershell
python -m pytest -q
python -m scripts.check_agent
python -m scripts.eval --offline
```

We tested this update locally: 1 integration test passed, conversation checks passed including ambiguous requests versus explicit surprise delegation, and 37/40 offline intents passed with zero constraint violations (3.25 average tools, 153.19 ms average, no model calls). Latency varies. The offline report is intentionally separate from the previous live report.

If you have not rotated previously exposed Neon/database and Google credentials, do so privately and update both local and Render settings (and your database client). Never commit credentials. Check your .gitignore includes .neon, .env, .venv/, *.db and node_modules/. Use explicit git add paths.

```powershell
git status
git add app/agent.py scripts/eval.py scripts/check_agent.py README.md eval_results_offline.json FINAL_VALIDATION.md
git diff --cached --stat
git commit -m "Improve ambiguous request handling and isolate offline evaluations"
git push origin main
```

Wait for Render's new deploy and CI to finish. Re-run:

```powershell
$baseUrl = "https://twiggy-genie-pcli.onrender.com"
Invoke-RestMethod -Uri "$baseUrl/health" -TimeoutSec 120
python -m scripts.check_mcp_http --base-url "$baseUrl"
python -m scripts.check_llm --base-url "$baseUrl"
python -m scripts.eval --base-url "$baseUrl" --limit 40
```

If the new Gemini-enabled remote run has zero model calls, that is plausible: the sample intents can be handled by deterministic rules and vague requests now clarify before model planning. The separate smoke test still proves the model is integrated. Do not claim an updated production score until measured. Preserve original 90% baseline in README, add the updated actual metrics, and commit the new remote eval_results.json after checking that it contains no secrets.
