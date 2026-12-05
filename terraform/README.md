# Terraform — Hetzner Cloud provisioning

Declares the production VPS this app runs on: one `hcloud_server` (cx23,
Ubuntu 26.04, hel1), an `hcloud_firewall` allowing only 22/80/443, and the
SSH key authorized for it.

## Current status

The server already exists — it was provisioned by hand through the Hetzner
Cloud console before this config was written. **This has not been run
against the live Hetzner account.** `terraform init` and `terraform
validate` have been run locally (no API token needed for either), so the
config is syntax-correct and internally consistent, but there is no
Terraform state file and no live token has touched it.

Running `terraform apply` as-is would try to **create a second server**,
not adopt the existing one, since Terraform has no state linking this
config to the real resource yet.

## To actually bring the existing server under Terraform management

1. Review this config against the real server's settings (server type,
   location, firewall rules) — they should already match, but confirm.
2. `terraform import hcloud_server.app <existing-server-id>`
3. `terraform import hcloud_firewall.web <existing-firewall-id>` (if one
   exists — the current server was set up with ufw directly on the host,
   not a Hetzner Cloud Firewall resource, so this may not apply yet)
4. `terraform plan` and read the diff carefully before ever running
   `apply` — a mismatched attribute can make Terraform want to
   destroy/recreate the real production box.

## Usage (fresh server, e.g. disaster recovery)

```
export TF_VAR_hcloud_token="..."          # from Hetzner Cloud Console > Security > API Tokens
export TF_VAR_ssh_public_key="$(cat ~/.ssh/id_ed25519.pub)"
terraform init
terraform plan
terraform apply
```

Then hand the resulting IP to Ansible (`../ansible/`) to configure it —
Terraform only provisions the box and network; OS hardening, Caddy, and
the app itself are Ansible's job.
