# Foundation only. No apply has been run. Collector/agent resources are NOT implemented.
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}
variable "region" { type = string }
variable "bucket_name" { type = string }
provider "aws" { region = var.region }
resource "aws_s3_bucket" "lake" {
  bucket = var.bucket_name
  force_destroy = false
  tags = { Project = "ConnectivityCopilot", Environment = "demo" }
}
resource "aws_s3_bucket_public_access_block" "lake" {
  bucket = aws_s3_bucket.lake.id
  block_public_acls = true
  block_public_policy = true
  ignore_public_acls = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule { apply_server_side_encryption_by_default { sse_algorithm = "AES256" } }
}
resource "aws_s3_bucket_versioning" "lake" {
  bucket = aws_s3_bucket.lake.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_glue_catalog_database" "lake" { name = "connectivity" }
resource "aws_athena_workgroup" "demo" {
  name = "connectivity-demo"
  configuration {
    enforce_workgroup_configuration = true
    bytes_scanned_cutoff_per_query = 100000000
    engine_version { selected_engine_version = "Athena engine version 3" }
    result_configuration { output_location = "s3://${aws_s3_bucket.lake.id}/query-results/" }
  }
}
