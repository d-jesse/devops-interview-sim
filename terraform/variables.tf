variable "hcloud_token" {
  description = "Hetzner Cloud API token. Set via TF_VAR_hcloud_token env var or a .tfvars file — never commit this."
  type        = string
  sensitive   = true
}

variable "ssh_public_key" {
  description = "Public key (contents, not a path) authorized for root login on first boot."
  type        = string
}

variable "server_name" {
  description = "Name of the Hetzner Cloud server resource."
  type        = string
  default     = "devops-interview-sim"
}

variable "location" {
  description = "Hetzner datacenter location."
  type        = string
  default     = "hel1"
}

variable "server_type" {
  description = "Hetzner Cloud server type."
  type        = string
  default     = "cx23"
}

variable "image" {
  description = "OS image for the server."
  type        = string
  default     = "ubuntu-26.04"
}
