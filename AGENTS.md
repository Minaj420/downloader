# AGENTS.md

This repository is developed with AI coding agents.

- Current state, next task and open decisions: `STATE.md`.
- Agent roles, task loop, review classes and gates: `docs/WORKFLOW.md`.
- OpenCode lead is the sole orchestrator. Claude Code subscription CLI provides Opus
  read-only advice and scoped implementation through `scripts/claude-agent.sh`:
  Sonnet is the default implementer; lead selects explicit `--model opus` for expert work.
  When to consult Opus (risk-based, not per milestone): `docs/WORKFLOW.md` step 2.
  Product decisions belong to the user.
  When Opus is consulted, lead exposes its advice and lead's own decision.
  GPT reviewer independently reviews both Sonnet and Opus code. One writer, at most one review fix round by default (exceptions: doc-only second round, user-approved extra round for code; see WORKFLOW step 6); no quota/auth retry
  or silent model fallback. CLI permissions are not an OS sandbox (see WORKFLOW).
  Lead announces “Uygulayıcı: Sonnet/Opus; gerekçe...” at each task start. Sonnet handles
  bounded ordinary reasoning; choose Opus upfront for hard/ambiguous work, high-impact
  migrations, transaction/concurrency/ownership, destructive filesystem/path safety/data
  loss, or meaningful API contract/architecture changes. Size/file count is not a criterion.
  Luna handles only mechanical low-risk work. Unclear product behaviour requires user choice.
  On resume, lead explicitly resends the initial requested_model via --model; no silent
  family switch or quota retry. Model changes do not reset the single review fix round.

GPT quota exhausted: the user may start the temporary Claude-only mode (`/claude-only`,
then `/devam-claude`; back with `/normal-mod`). Rules in `docs/WORKFLOW.md`.

## Starting a task

1. Read the `PRODUCT_SPEC.md` and `ARCHITECTURE.md` sections that are authoritative for the task at hand; you do not need to re-read whole documents for every task.
2. Inspect the existing code and tests before proposing changes.
3. Do not assume undocumented requirements; do not start backlog/future work unless explicitly requested.
4. If a change would conflict with the specs, surface the conflict before implementing it.

## Working rules

- Work in small, reviewable increments scoped to the requested milestone; preserve existing working behaviour.
- Do not introduce unnecessary infrastructure or abstractions (no Redis, Celery, PostgreSQL, Kubernetes, microservices, or similar unless explicitly requested).
- Keep `yt-dlp` and FFmpeg behind integration boundaries; keep filesystem operations behind the storage layer.
- Never build shell command strings from user input; never expose arbitrary filesystem paths for deletion or execution.
- Do not put business rules only in the frontend; use migrations for database schema changes.

## Proportionality

- Threat model: a single owner on a private homelab, reached over Tailscale, with occasional access by a few trusted friends. There is no public exposure and no login.
- Match rigor to real impact. Low-likelihood, low-impact issues under this model are recorded as accepted risks (one line in `STATE.md`), not fixed with new machinery.
- Full rigor for data loss, silent corruption, path escape and destructive filesystem behaviour means: the application must not damage user files through its own bugs, wrong paths or bad input (URLs, metadata, file names from sources).
- Out of scope as attackers: anyone with shell access to the host or container, write access to mounted folders (staging, Library, Plex), or the ability to race the application's own filesystem operations (TOCTOU swaps, symlink planting). Such a person can already change or delete those files directly. Findings that require them are recorded as accepted risks, not fixed.
- When a decision is needed from the user, ask in plain Turkish, list the options, and recommend the simplest one that works.
- Review: a finding blocks a commit only if it states a concrete trigger under the threat model: who or what causes it (the owner's normal use, a source/URL, a restart, a crash, a full disk). Without a realistic trigger it is a should-fix or an accepted risk.
- Before adding a new safeguard or test for a rare edge case, identify in the task brief a realistic trigger under the existing threat model, potential user harm, and why a simpler approach is insufficient. Do not add new mechanisms for low-likelihood, low-impact cases. For data loss, silent corruption, or path escape, a credible trigger is enough; do not wait for a real-world failure.

## Deployment intent

- Target: one Docker/Podman container on the owner's homelab (`compose.yml`). Public hosting is out of scope.
- Real deployment practice (non-root container, pinned tool versions, CI) is welcome when it stays in deployment files and does not complicate application code.

## Validation

- Add or update tests for changed behaviour.
- Small bounded tasks: run only the relevant targeted checks. Milestone/final closure: run the full gates on the current working tree.

Backend: `ruff check .`, `mypy app tests` and `pytest`.

Frontend: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, `npm run check:contrast`.

Only run commands that are actually configured in the repository; report clearly when a command is not configured instead of pretending it passed. For Docker-related changes, verify that the image builds and the application starts successfully when practical.
- Ürün davranışını değiştiren bir milestone veya alt milestone kapanmadan önce lead, kullanıcıdan gerçek kullanım smoke'u ister: neyin deneneceğini 3–5 maddelik bir listeyle verir; kullanıcı sonucu bildirmeden kapanış yapılmaz.
- Kullanıcının gerçek kullanım smoke listeleri Docker Compose kurulumu üzerinden hazırlanır; host FFmpeg sonucu container binary doğrulaması sayılmaz.

## Git

- Inspect `git status` before making changes; do not overwrite unrelated user changes.
- Read-only commands (`status`, `diff`, `log`, `show`, `fetch`) and non-destructive branch switches (`switch`/`checkout` to change branches) are normal workflow operations when the task and permissions call for them.
- The orchestrator (`lead` in OpenCode `/devam`) commits each task automatically once it has passed review and its checks unless the task forbids it: stage only files actually changed by the task one by one (never `git add .`/`-A`), one commit per task with `git commit -m <title> -m <body>`; title `type(task-code): description`, short body per `docs/WORKFLOW.md`. Update `STATE.md` only when the real continuation state changes (see WORKFLOW). Worker agents never commit or edit STATE.md.
- Never push unless the user explicitly asks.
- Never run destructive or history-rewriting operations (`reset --hard`, file-deleting `clean`, force push, change-discarding `restore`, `rebase`, `commit --amend`, or any history rewrite) without an explicit user request.

## Communication

- Respond to the user in Turkish unless explicitly asked to use another language.
- Report progress and the next task with the milestone number/name, sub-task code and a short description.
- When starting a task, briefly state what you found, what you intend to change, and any key assumption.
- When finished, report files changed, behaviour implemented, checks actually run (with results), and any remaining issue or follow-up.
