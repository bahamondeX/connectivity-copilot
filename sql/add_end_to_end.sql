-- Existing deployments ONLY, after checking the column does not already exist.
-- Not executed. Migrate Iceberg, staging schema and recreate the hourly view together.
ALTER TABLE connectivity.measurements ADD COLUMNS (end_to_end_ms double);
-- Update the staging table schema before running the revised MERGE from iceberg.sql.
-- Historical Parquet without this field must read as NULL, never inferred zero.
