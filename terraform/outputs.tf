# What the pipeline needs to know about the infrastructure. `terraform output
# -raw env` prints the lines to paste into .env.

output "bucket_name" {
  description = "The data-lake bucket."
  value       = google_storage_bucket.lake.name
}

output "bucket_url" {
  description = "The data lake as a gs:// URL."
  value       = google_storage_bucket.lake.url
}

output "datasets" {
  description = "The four BigQuery datasets, by zone."
  value       = { for zone, dataset in google_bigquery_dataset.zone : zone => dataset.dataset_id }
}

output "service_account_email" {
  description = "The identity the pipeline runs as."
  value       = google_service_account.pipeline.email
}

output "impersonation_command" {
  description = "Run once on a machine that should execute the pipeline (needs a principal from pipeline_operators)."
  value       = "gcloud auth application-default login --impersonate-service-account=${google_service_account.pipeline.email}"
}

output "env" {
  description = "Lines for .env so the pipeline targets this infrastructure."
  value       = <<-EOT
    GCP_PROJECT_ID=${var.project_id}
    GCP_REGION=${var.region}
    GCS_RAW_BUCKET=${google_storage_bucket.lake.name}
    BIGQUERY_DATASET_PREFIX=${var.dataset_prefix}
  EOT
}
