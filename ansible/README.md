# Ansible — server configuration

Codifies everything the production VPS was actually set up with by hand
over SSH this session: base hardening (ufw, fail2ban, unattended-upgrades,
disabling SSH password auth), Caddy + its config, the `deploy` user and
its narrowly scoped sudo rule (CI/CD restarts only), the Python venv, and
the systemd unit.

## Status

Validated against the real production server in `--check --diff` (dry
run, non-mutating) on 2026-12-05. Result: 22 tasks ok, 0 failed, 0
unreachable. A handful of "changed" results are check-mode artifacts, not
real drift — `apt: update_cache` and the `pip` module both always report
`changed` under `--check` since neither can fully resolve without
actually running; same for `ufw`'s port-allow rules, which already exist
on the box but were originally added through a named app profile
(`22/tcp (OpenSSH)`) rather than this playbook's plain port-number form,
so ufw's idempotency check doesn't recognize them as equivalent — applying
this for real would just add a second, redundant rule for the same port,
not remove or change the existing one.

Run again on 2026-12-09, after the backup tasks were added and the
snapshot timer had been installed by hand: 25 tasks ok, 0 failed, 6
skipped (the Litestream tasks, which are off by default). The snapshot
directory, units and timer tasks reported no change, so the playbook
matches what is on the server. The same check-mode artifacts as before
reported `changed`, plus the repository checkout when the server was one
commit behind.

Two real things the dry run caught, both already fixed:
- The base-package list included `python3-pip`, which isn't actually
  needed (`python3 -m venv` bootstraps its own pip via `ensurepip`) and
  would have pulled in `build-essential` + a full gcc/g++ toolchain — 60
  extra packages — for no benefit. Removed from `site.yml`.
- `data/` on the live server was `0755` (world-listable directory,
  though the sensitive files inside are already `0600`/`0640`); the
  playbook wants `0750`. Applied directly with a single `chmod` since it
  only tightens access and touches nothing else — confirmed by a second
  dry run showing no diff on that task.

**Not yet run for real** (`ansible-playbook` without `--check`) against
the live box — only the dry run above. Review the diff output yourself
before doing that; a dry run is strong evidence, not a guarantee.

## Deliberately NOT this playbook's job

- **The question bank** (`data/question_bank.json`) — gitignored on
  purpose, deployed by hand via `scp`, never through git or Ansible. See
  the comment in `.gitignore` for why.
- **`.env` secrets** — the playbook only bootstraps `.env` from
  `.env.example` if `.env` doesn't already exist (`force: false`), so a
  re-run can never clobber real secrets. Setting real values is still a
  manual, one-time step.
- **Joining Tailscale** — needs a fresh auth key each time
  (`tailscale up --authkey=...`), which isn't idempotently re-runnable
  the same way as everything else here, so it's left as a documented
  manual step rather than baked into the playbook.

## Usage

```
ansible-galaxy collection install -r requirements.yml   # community.general, ansible.posix
ansible-playbook -i inventory.ini site.yml --check --diff   # dry run first, always
ansible-playbook -i inventory.ini site.yml \
  -e 'deploy_ssh_public_keys=["ssh-ed25519 AAAA... you@laptop"]'
```

`deploy_ssh_public_keys` is intentionally not hardcoded in `site.yml` —
pass it with `-e` or in `host_vars/` so this file never has to change
just because a laptop key rotates.
