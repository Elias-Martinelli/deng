# Terraform and provider versions.
#
# The provider version is pinned twice on purpose: `~> 8.0` here says which
# major version the configuration is written for, and the committed
# `.terraform.lock.hcl` pins the exact build (with checksums) that `terraform
# init` downloads - so a reviewer gets the provider we validated, not whatever
# was released this morning. `terraform init -upgrade` moves the lock.

terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.0"
    }
  }

  # State is local by default (terraform.tfstate, git-ignored). For a team, keep
  # it in a GCS bucket instead: copy backend.tf.example to backend.tf and run
  # `terraform init -migrate-state`. See terraform/README.md.
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Every resource that supports labels gets these, so the project's cost
  # report can be filtered to this pipeline.
  default_labels = local.labels
}
