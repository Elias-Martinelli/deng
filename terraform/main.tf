# Cloud infrastructure of the final milestone (ADR-007).
#
#   one Cloud Storage bucket   the data lake: every API answer, exactly as
#                              received, under raw/<table>/ingestion_date=<day>/
#   four BigQuery datasets     raw, staging, curated, meta - the same four zones
#                              as the PostgreSQL schemas of the local pipeline
#   one service account        what the pipeline runs as, with least privilege
#
# What Terraform deliberately does NOT create:
#   * tables - they are created by `make cloud-init` from sql/bigquery/schema/,
#     next to the SQL that writes them. The schema changes with the
#     transformation code; the infrastructure does not.
#   * service-account keys - a key would end up in the state file and on a
#     laptop. Operators impersonate the account instead (short-lived tokens).

locals {
  bucket_name = coalesce(var.bucket_name, "${var.project_id}-deng-lake")

  labels = {
    project     = "deng-cl-intelligence"
    environment = var.environment
    managed-by  = "terraform"
  }

  # Same zones and meaning as the PostgreSQL schemas (sql/schema/001_schemas.sql).
  datasets = {
    raw     = "Raw zone: every API answer loaded from the data lake (gs://${local.bucket_name}/raw/) per ingestion date. Rebuildable from the bucket at any time."
    staging = "Typed, flattened tables derived from raw. Rebuilt on every run."
    curated = "The data product: facts and dimensions with a stated grain, and the training snapshot a model reads."
    meta    = "Pipeline run log and data-quality results."
  }

  required_services = [
    "bigquery.googleapis.com",
    "storage.googleapis.com",
    "iam.googleapis.com",
    # Issues the short-lived tokens that impersonation uses.
    "iamcredentials.googleapis.com",
  ]
}

resource "google_project_service" "required" {
  for_each = toset(local.required_services)
  service  = each.value

  # Never switch an API off on destroy: something else in the project may use it.
  disable_on_destroy = false
}

# --------------------------------------------------------------------------
# The data lake
# --------------------------------------------------------------------------
resource "google_storage_bucket" "lake" {
  name          = local.bucket_name
  location      = var.region
  storage_class = "STANDARD"
  force_destroy = var.force_destroy

  # IAM on the bucket only, no per-object ACLs; nothing is ever public.
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Object names are deterministic per question and day, so a rerun of the
  # same day overwrites the object - exactly like the upsert of the local raw
  # zone. Versioning keeps the overwritten answer for a while, so a bad rerun
  # can be undone; the lifecycle rule below then deletes it.
  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = var.noncurrent_version_retention_days
      with_state                 = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.required]
}

# --------------------------------------------------------------------------
# The warehouse: one dataset per zone
# --------------------------------------------------------------------------
resource "google_bigquery_dataset" "zone" {
  for_each = local.datasets

  dataset_id    = "${var.dataset_prefix}_${each.key}"
  friendly_name = "${var.dataset_prefix} ${each.key}"
  description   = each.value
  # Must equal the bucket's location: BigQuery loads only from a co-located bucket.
  location                   = var.region
  delete_contents_on_destroy = var.force_destroy

  depends_on = [google_project_service.required]
}

# --------------------------------------------------------------------------
# Identity and least-privilege access
# --------------------------------------------------------------------------
resource "google_service_account" "pipeline" {
  account_id   = var.service_account_id
  display_name = "DENG pipeline"
  description  = "Runs the batch pipeline: writes the data lake, loads and transforms the BigQuery datasets."

  depends_on = [google_project_service.required]
}

# Objects of this one bucket: list, read, create and overwrite (a rerun of a day
# replaces that day's object). Not the bucket's settings, not its IAM policy,
# and no other bucket in the project.
resource "google_storage_bucket_iam_member" "pipeline_objects" {
  bucket = google_storage_bucket.lake.name
  role   = "roles/storage.objectUser"
  member = google_service_account.pipeline.member
}

# Create, replace and query tables - in the four datasets of this pipeline only.
resource "google_bigquery_dataset_iam_member" "pipeline_data_editor" {
  for_each = google_bigquery_dataset.zone

  dataset_id = each.value.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = google_service_account.pipeline.member
}

# Starting a query or a load job is a project-level permission in BigQuery;
# which tables a job may touch is still decided by the dataset roles above.
resource "google_project_iam_member" "pipeline_job_user" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = google_service_account.pipeline.member
}

# Who may act as the pipeline: `gcloud auth application-default login
# --impersonate-service-account=<email>` then yields short-lived tokens.
resource "google_service_account_iam_member" "operators_impersonate" {
  for_each = toset(var.pipeline_operators)

  service_account_id = google_service_account.pipeline.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = each.value
}

# The consumers of the data product read the curated zone and nothing else.
resource "google_bigquery_dataset_iam_member" "curated_readers" {
  for_each = toset(var.curated_readers)

  dataset_id = google_bigquery_dataset.zone["curated"].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = each.value
}
