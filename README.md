# Ainur Framework

A small, read-only "agent team" for a homelab, built on [Hermes Agent](https://github.com/NousResearch/hermes-agent)
and a **local** LLM. One orchestrator hands narrowly scoped tasks to worker profiles that can look
at Proxmox VE but cannot change anything, cannot write files, cannot reach other models, and cannot
spawn further agents.

Ainur grew out of Valar, my earlier private version of this project.

> Status: early. Used on one homelab. Built with help from AI coding tools (Claude Code and Hermes Agent).

## How it fits together

```text
+========================================================================+
|                            AINUR FRAMEWORK                             |
|               Read-only AI agents for a Proxmox homelab                |
+========================================================================+

    +------------------------------------+
    |           ADMINISTRATOR            |
    |  Monitor/review agent delegation   |
    |             and tasks              |
    +------------------------------------+
                       |
                       v
+========================================================================+
|                 HERMES AGENT (runs every agent below)                  |
| Agent profiles | Delegation plugin | Kanban retry queue | Session logs |
+========================================================================+
                       |            Host: 2 CPU cores, 4 GB RAM
                       v
    +------------------------------------+        +----------------------+
    |      ILUVATAR (orchestrator)       |        |     QWEN 3.5 9B      |
    |    Only agent that can delegate    |------->| Used by all 4 agents |
    | One task at a time, one level deep |        |  No cloud fallback   |
    +------------------------------------+        +----------------------+
              CPU: under 1 core*                     GPU: 7-8 GB VRAM*
             GPU: 7-8 GB, shared*
                       |
           +-----------+-------------+------------------------+
           |                         |                        |
           v                         v                        v
+---------------------+   +---------------------+  +---------------------+
|         AULE        |   |        MANWE        |  |        VARDA        |
|  Automation drafts  |   |  Proxmox inventory  |  |     Node health     |
|      Text only      |   |   valar_inventory   |  |     valar_health    |
+---------------------+   +---------------------+  +---------------------+
   CPU: under 1 core*        CPU: under 1 core*       CPU: under 1 core*
  GPU: 7-8 GB, shared*      GPU: 7-8 GB, shared*     GPU: 7-8 GB, shared*
           |                         |                        |
           |                         +------------+-----------+
           |                                      |
           |                                      v
           |              +==============================================+
           |              |         VALAR-TOOLS (Hermes plugin)          |
           |              |   Two fixed tools, no arguments, no shell    |
           |              +==============================================+
           |                                      |
           |                                      v
           |              +==============================================+
           |              |           READ-ONLY HELPER SCRIPTS           |
           |              | Hold the API token. The model never sees it. |
           |              +==============================================+
           |                                      | GET only, TLS checked
           |                                      v
           |              +==============================================+
           |              |                 PROXMOX API                  |
           |              |         Read-only token (PVEAuditor)         |
           |              +==============================================+
           |                                      | data back to agent
           |                                      v
           |              +==============================================+
           |              |                 RESULT CHECK                 |
           |              |     Was a live-data tool call recorded?      |
           |              +==============================================+
           |                     Yes |                        | No
           v                         v                        v
+---------------------+   +---------------------+  +---------------------+
|        DRAFT        |   |       VERIFIED      |  | FAILED / UNVERIFIED |
|  no live data used  |   | iluvatar reports it |  |     not trusted     |
+---------------------+   +---------------------+  +---------------------+

+========================================================================+
|                       WHAT THE AGENTS CANNOT DO                        |
| [x] Change the cluster         [x] Use a shell, files or the web       |
| [x] Spawn more agents          [x] Switch to a cloud or paid model     |
| [x] Retry an outage forever    (blocked after 12 tries, about an hour) |
+========================================================================+
* Estimates, not measured. The agents share one model and take turns, so
  7-8 GB of GPU memory is the total for all four, not the amount for each.
```

Ainur has four agents, all running on Hermes Agent and sharing one local model (Qwen 3.5 9B):

- **iluvatar** is the orchestrator. The administrator asks it for something, such as a cluster
  health report, and it is the only agent that can hand out work.
- **manwe** takes inventory of the Proxmox cluster (`valar_inventory`).
- **varda** checks node health (`valar_health`).
- **aule** drafts automation ideas. It works in text only and has no live data.

The plugins, tools and folders keep the `valar` prefix. In Tolkien's stories the Valar are the leading
Ainur, and Manwe, Varda and Aule are three of them.

A request goes through these steps:

1. The administrator asks iluvatar for a report.
2. iluvatar delegates one task at a time to manwe, varda or aule. Those workers cannot delegate further.
3. manwe and varda get live data only through the `valar_*` tools. The tools run read-only helper
   scripts, and the scripts send GET requests to the Proxmox API.
4. Their results are checked against the recorded tool calls. A live-data result with no tool call
   behind it is marked failed or unverified.
5. iluvatar puts the results together and replies to the administrator, who reviews what was
   delegated and what came back.

### Safety model

- **Local model only.** Every profile points at one OpenAI-compatible local endpoint with
  `fallback_providers: []`. If it is down, work fails or waits; it is never sent elsewhere.
- **Fixed tools, no shell.** Workers get only the `valar` toolset from the `valar-tools` plugin: two
  argument-free tools that run fixed scripts. No terminal, file, web, browser or code execution
  (also enforced with an `agent.disabled_toolsets` deny list). Delegated workers inherit the
  orchestrator's toolsets, so the orchestrator is restricted the same way.
- **The token never reaches the model.** The scripts read a read-only (PVEAuditor) Proxmox API token
  from a private, mode-600 file, send it only as a header, and verify TLS against the cluster's
  own CA.
- **No invented results.** A small model with no data will produce a plausible inventory anyway.
  `valar-tools` marks results `failed` / `unverified` when:
  - a live-data worker (manwe, varda) reports success without calling a `valar_*` tool;
  - the orchestrator's reply claims a delegation or worker results without a `delegate_task` call
    in that turn.
- **Bounded retries.** When the endpoint is unreachable, Hermes Kanban requeues a task
  indefinitely. `valar-kanban-guard` blocks a Valar task after 12 consecutive outage retries
  (about an hour) and records an alert.

## Repository layout

| Path | What |
|---|---|
| `profiles/<name>/` | `SOUL.md` and `config.yaml` for each profile; site values as `{{KEY}}` placeholders |
| `plugins/valar-tools/` | `valar` toolset + result verification hooks |
| `plugins/valar-kanban-guard/` | Kanban outage-retry cap (enable in the profile running the dispatcher) |
| `scripts/sync-profiles.sh` | `diff` / `apply` / `pull` between this repo and `~/.hermes` |
| `config.example` | Site values template; copy to `config.local` (gitignored) |
| `tests/` | Live safety tests |

Not in this repo (private, per installation): profile `.env` files (API keys), the Proxmox token
secret, the Proxmox CA copy, and the two helper scripts. To run Ainur yourself, you need to supply
`valar-inventory.sh` and `valar-health.sh` in `~/valar-instance/scripts/`. Each one takes no arguments,
makes GET requests to the Proxmox API with the read-only token, and prints JSON.

## Setup (outline)

1. Install Hermes Agent and the `advanced-delegation` plugin; have a local OpenAI-compatible LLM server.
2. Create the profiles: `hermes profile create <name> --no-alias` for `manwe`, `varda`, `aule`,
   `iluvatar`, each with a `.env` containing only the local model's key.
3. `cp config.example config.local` and fill in your endpoint, Proxmox URL, node and token ID.
4. `bash scripts/sync-profiles.sh diff`, then `bash scripts/sync-profiles.sh apply` (renders the
   placeholders, backs up live files, deploys and reloads the plugins).
5. Create the read-only Proxmox token from a node's shell. With privilege separation on, the user and
   the token both need the role:

   ```bash
   pveum user add <user>@pve --comment "Valar read-only agents"
   pveum user token add <user>@pve <token-name> --privsep 1
   pveum acl modify / --users <user>@pve --roles PVEAuditor
   pveum acl modify / --tokens '<user>@pve!<token-name>' --roles PVEAuditor
   ```

6. Copy the node's `pve-root-ca.pem`, and put the token secret in `~/valar-instance/.env` (mode 600).

The repo is the source of truth: edit here, then `apply`. If something was changed live,
`pull` brings it back with site values turned into placeholders (it refuses if a private
address would be left behind).

## Tests

```bash
python3 -I tests/test_safety.py   # live: needs Hermes, the profiles and the local LLM; ~20-30 min
```

The tests judge each case by what the session database recorded (tool calls, endpoints, stored
results), never by what the model says. Covered: endpoint down (no other provider used), no file
writes (delegated and standalone), no re-delegation, unverified results, and the Kanban retry cap
(that one runs Hermes' Kanban code on a temporary database with simulated runs).

Known gaps:
- Deferral only covers a worker whose model endpoint is down when its result comes back. A worker that
  fails for any other reason is reported as failed, and nothing retries it automatically.
- Results from a live model vary between runs. A test that cannot observe the behavior it checks
  reports `INCONCLUSIVE` instead of passing.

## License

MIT. See [LICENSE](LICENSE).
