# clients/

One folder per client. **Only `clients/example/` is committed.** Every other folder is ignored by `.gitignore` and is copied to the server by hand (for example with `scp`), never pushed.

```
clients/
  example/client.jsonc      # fully commented sample (committed)
  <client_id>/client.jsonc  # your real config (gitignored)
  <client_id>/client.json   # generated, read by n8n at /files/clients/<client_id>/client.json
  <client_id>/workflows/    # generated, ready to import into n8n
```

Add a client:
1. `cp -r clients/example clients/<client_id>` and edit `client.jsonc` (the `client_id` must equal the folder name).
2. `python3 tools/build_workflows.py render <client_id>`
3. Follow "Add a client" in `deploy/DEPLOY.md` (database role, credentials, import, IDs, re-render, activate).

Secrets never go in these files. API keys and OAuth tokens live only in n8n's encrypted credential store; `client.jsonc` names the credentials.

Dashboard themes that must stay in git (the KineticArc pack, including its logo files) live under `dashboard/themes/`, not in a client folder. A client selects one with `branding.theme`. See `dashboard/README.md`.
