ALTER TABLE citation ADD COLUMN source_location JSON;
ALTER TABLE document_version ADD COLUMN valid_from DATE, ADD COLUMN valid_until DATE,
 ADD COLUMN revision_no INT NOT NULL DEFAULT 1;
CREATE TABLE retrieval_trace (
 run_id CHAR(36) PRIMARY KEY, ranks JSON NOT NULL, FOREIGN KEY(run_id) REFERENCES agent_run(id)
);
