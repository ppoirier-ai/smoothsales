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

`dashboard.messages` in `client.jsonc` is optional copy for the dashboard Messages tab (emails and other customer-facing templates). It is not sent automatically. See `dashboard/README.md`.
