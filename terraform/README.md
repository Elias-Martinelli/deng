# Terraform — the cloud infrastructure

Everything the cloud path of the pipeline needs in Google Cloud, and nothing
more ([ADR-007](../docs/adr/ADR-007-cloud-lake-and-warehouse.md)):

| Resource | Name (defaults) | Why |
|---|---|---|
| Cloud Storage bucket | `<project-id>-deng-lake` | the data lake: every API answer as received, under `raw/<table>/ingestion_date=<day>/` |
| BigQuery datasets | `cl_intelligence_raw`, `_staging`, `_curated`, `_meta` | the four zones of the warehouse, the same as the PostgreSQL schemas |
| Service account | `deng-pipeline@<project-id>.iam.gserviceaccount.com` | the identity the pipeline runs as |
| IAM bindings | see below | least privilege for that identity |
| APIs | BigQuery, Cloud Storage, IAM, IAM Credentials | enabled if not yet on (never disabled on destroy) |

Tables are **not** created here: `make cloud-init` creates them from
[`sql/bigquery/schema/`](../sql/bigquery/schema/), next to the SQL that writes
them. Infrastructure changes rarely; the schema changes with the code.

## Prerequisites

* Terraform ≥ 1.6 and the [gcloud CLI](https://cloud.google.com/sdk/docs/install).
* A Google Cloud project **with billing enabled** (the free trial or education
  credits are enough). The BigQuery sandbox without billing cannot run the DML
  statements the pipeline uses (`INSERT`, `DELETE`). Expected cost of this
  project: within the free tier (1 TB queries and 10 GB BigQuery storage per
  month; the lake holds a few hundred MB per season).
* For the person running `terraform apply`: *Owner* of the project, or these
  roles - Service Usage Admin, Storage Admin, BigQuery Admin, Service Account
  Admin, Project IAM Admin.

## Commands

```bash
gcloud auth application-default login        # your own identity, used by Terraform
cp terraform/terraform.tfvars.example terraform/terraform.tfvars   # set project_id + pipeline_operators

make tf-init        # terraform init: downloads the provider pinned in .terraform.lock.hcl
make tf-validate    # terraform fmt -check + validate (also runs in CI, no cloud access needed)
make tf-plan        # what would change - read it before applying
make tf-apply       # create / update the infrastructure
make tf-output      # bucket, datasets, service account, and the lines for .env
make tf-destroy     # remove it again (a bucket with objects only with force_destroy = true)
```

`make tf-output` ends with an `env` block - paste it into `.env`:

```text
GCP_PROJECT_ID=your-gcp-project-id
GCP_REGION=europe-west6
GCS_RAW_BUCKET=your-gcp-project-id-deng-lake
BIGQUERY_DATASET_PREFIX=cl_intelligence
```

Then let your machine act as the pipeline's service account (once; your
principal must be listed in `pipeline_operators`):

```bash
gcloud auth application-default login \
  --impersonate-service-account=deng-pipeline@your-gcp-project-id.iam.gserviceaccount.com
```

The pipeline then uses short-lived tokens of that account through Application
Default Credentials. **No key file is created anywhere**, so none can leak into
git, a Docker image or the Terraform state.

## Who may do what

| Principal | Role | Scope | Allows |
|---|---|---|---|
| pipeline service account | `roles/storage.objectUser` | the lake bucket only | list, read, create, overwrite objects - no bucket settings, no IAM |
| pipeline service account | `roles/bigquery.dataEditor` | the four datasets only | create, replace, query tables and views |
| pipeline service account | `roles/bigquery.jobUser` | project | start query and load jobs (which tables a job may touch is still decided per dataset) |
| `pipeline_operators` | `roles/iam.serviceAccountTokenCreator` | the service account | run the pipeline as it (impersonation) |
| `curated_readers` | `roles/bigquery.dataViewer` | curated dataset | read the data product, nothing else |

## Design notes

* **One location.** Bucket and datasets share `region` (default
  `europe-west6`, Zurich): BigQuery loads only from a co-located bucket, and
  the data stays in Switzerland.
* **Versioned lake.** Object names are deterministic per question and day, so
  a rerun overwrites the day's object (idempotent, like the local upsert).
  Versioning keeps the overwritten answer for `noncurrent_version_retention_days`
  (30), then the lifecycle rule deletes it.
* **Nothing public.** Uniform bucket-level access and enforced public access
  prevention: no object ACLs, no public URL.
* **Labels** (`project`, `environment`, `managed-by`) on every resource, so the
  billing report can be filtered to this pipeline.
* **State** is local and git-ignored by default. For two machines, keep it in
  a GCS bucket: [`backend.tf.example`](backend.tf.example).
* **The provider lock** (`.terraform.lock.hcl`) is committed: a reviewer's
  `terraform init` installs the provider build that was validated here.
