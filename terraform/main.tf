# Describes the production VPS this app runs on.
#
# STATUS: written to match the server as it was actually provisioned by
# hand in Hetzner Cloud's console; not yet imported into Terraform state.
# Running `terraform apply` against this right now would try to CREATE a
# second server, not adopt the existing one. See terraform/README.md
# before running anything here against the real Hetzner account.

terraform {
  required_version = ">= 1.6"
  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.48"
    }
  }
}

provider "hcloud" {
  token = var.hcloud_token
}

resource "hcloud_ssh_key" "deploy" {
  name       = "${var.server_name}-deploy"
  public_key = var.ssh_public_key
}

resource "hcloud_firewall" "web" {
  name = "${var.server_name}-firewall"

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "80"
    source_ips = ["0.0.0.0/0", "::/0"]
  }

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "443"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
}

resource "hcloud_server" "app" {
  name         = var.server_name
  server_type  = var.server_type
  image        = var.image
  location     = var.location
  ssh_keys     = [hcloud_ssh_key.deploy.id]
  firewall_ids = [hcloud_firewall.web.id]

  public_net {
    ipv4_enabled = true
    ipv6_enabled = true
  }

  # Base OS hardening (ufw, fail2ban, unattended-upgrades, the deploy
  # user, PasswordAuthentication no) and the application itself are
  # Ansible's job (../ansible/site.yml), not cloud-init — keeps
  # provisioning and configuration cleanly separated and idempotently
  # re-runnable without recreating the server.
}
