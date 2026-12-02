# Inputs. Only `project_id` is required; everything else has a default that
# matches .env.example, so `terraform apply -var project_id=...` is enough.
# Copy terraform.tfvars.example to terraform.tfvars (git-ignored) to keep them.

variable "project_id" {
  description = "Google Cloud project that hosts the data lake and the warehouse."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a Google Cloud project ID (6-30 lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = <<-EOT
    Location of the bucket and of all four BigQuery datasets. They must be the
    same: BigQuery loads from a bucket only in the dataset's location.
    europe-west6 is Zurich - the data stays in Switzerland.
  EOT
  type        = string
  default     = "europe-west6"
}

variable "bucket_name" {
  description = "Name of the data-lake bucket. Bucket names are global, so the default prefixes the project ID."
  type        = string
  default     = null
}

variable "dataset_prefix" {
  description = "Prefix of the four datasets: <prefix>_raw, _staging, _curated, _meta. Must match BIGQUERY_DATASET_PREFIX in .env."
  type        = string
  default     = "cl_intelligence"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,60}$", var.dataset_prefix))
    error_message = "dataset_prefix may contain lowercase letters, digits and underscores only."
  }
}

variable "service_account_id" {
  description = "Account ID of the service account the pipeline runs as."
  type        = string
  default     = "deng-pipeline"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.service_account_id))
    error_message = "service_account_id must be 6-30 lowercase letters, digits or hyphens."
  }
}

variable "pipeline_operators" {
  description = <<-EOT
    Principals allowed to run the pipeline as its service account by
    impersonation, e.g. ["user:you@example.com"]. No key file is ever created:
    `gcloud auth application-default login --impersonate-service-account=...`
    gives a short-lived token instead.
  EOT
  type        = list(string)
  default     = []
}

variable "curated_readers" {
  description = "Principals that may read the data product (the curated dataset) - e.g. the data scientist. Read-only."
  type        = list(string)
  default     = []
}

variable "noncurrent_version_retention_days" {
  description = "How long an overwritten raw object (a rerun of the same day) is kept as an old version before it is deleted."
  type        = number
  default     = 30

  validation {
    condition     = var.noncurrent_version_retention_days >= 1
    error_message = "Keep overwritten versions for at least one day."
  }
}

variable "force_destroy" {
  description = "Let `terraform destroy` delete a bucket that still holds objects and datasets that still hold tables. Keep false for anything you care about."
  type        = bool
  default     = false
}

variable "environment" {
  description = "Label value that separates e.g. a course project from a personal sandbox."
  type        = string
  default     = "hs26"
}
