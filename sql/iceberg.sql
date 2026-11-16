-- TEMPLATE ONLY: replace bucket; use Athena engine v3. No SQL has been executed in AWS.
CREATE TABLE connectivity.measurements (
 id string, observed_at timestamp, target string, vantage string, source string,
 mode string, status string, error string, http_status int, dns_ms double,
 tcp_ms double, tls_ms double, post_tls_ttfb_ms double, total_ms double, selected_ip string, end_to_end_ms double
)
PARTITIONED BY (day(observed_at))
LOCATION 's3://REPLACE_ME/warehouse/measurements/'
TBLPROPERTIES ('table_type'='ICEBERG', 'format'='parquet');
-- Register a Parquet staging table separately; one serialized writer per batch.
-- The MERGE must commit Iceberg metadata; simply uploading Parquet is insufficient.
MERGE INTO connectivity.measurements t
USING connectivity.measurements_staging s ON t.id=s.id
WHEN NOT MATCHED THEN INSERT VALUES
(s.id,s.observed_at,s.target,s.vantage,s.source,s.mode,s.status,s.error,
s.http_status,s.dns_ms,s.tcp_ms,s.tls_ms,s.post_tls_ttfb_ms,s.total_ms,s.selected_ip,s.end_to_end_ms);
CREATE VIEW connectivity.hourly AS
SELECT date_trunc('hour',observed_at) AS hour, target,vantage,mode,
 count(*) AS samples, count_if(status <> 'ok') AS failed,
 approx_percentile(total_ms,0.5) AS median_total_ms,
 approx_percentile(end_to_end_ms,0.5) AS median_end_to_end_ms,
 count(end_to_end_ms) AS end_to_end_samples
FROM connectivity.measurements GROUP BY 1,2,3,4;
