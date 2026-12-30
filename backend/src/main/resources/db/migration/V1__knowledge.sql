CREATE TABLE tenant (id varchar(80) PRIMARY KEY);
CREATE TABLE member_account (
 id varchar(100) PRIMARY KEY, tenant_id varchar(80) NOT NULL, username varchar(32) NOT NULL,
 member_role enum('admin','employee') NOT NULL, access_groups json NOT NULL, password_hash char(60) NOT NULL,
 UNIQUE(tenant_id,username), FOREIGN KEY (tenant_id) REFERENCES tenant(id)
);
CREATE TABLE knowledge_base (
 id char(36) PRIMARY KEY, tenant_id varchar(80) NOT NULL UNIQUE, FOREIGN KEY(tenant_id) REFERENCES tenant(id)
);
CREATE TABLE document (
 id char(36) PRIMARY KEY, tenant_id varchar(80) NOT NULL, kb char(36) NOT NULL, title varchar(240) NOT NULL,
 published char(36), target char(36) NOT NULL, created timestamp(6) DEFAULT CURRENT_TIMESTAMP(6),
 FOREIGN KEY(kb) REFERENCES knowledge_base(id), INDEX(tenant_id)
);
CREATE TABLE document_acl (
 doc char(36), actor varchar(100), PRIMARY KEY(doc,actor),
 FOREIGN KEY(doc) REFERENCES document(id), FOREIGN KEY(actor) REFERENCES member_account(id)
);
CREATE TABLE document_version (
 id char(36) PRIMARY KEY, doc char(36) NOT NULL, fingerprint char(64) NOT NULL,
 object_key varchar(240) NOT NULL, original_name varchar(240) NOT NULL, pages int,
 published_attempt char(36), UNIQUE(doc,fingerprint), FOREIGN KEY(doc) REFERENCES document(id)
);
CREATE TABLE build_job (
 id char(36) PRIMARY KEY, version_id char(36) NOT NULL UNIQUE, trace char(36) NOT NULL,
 stage varchar(32) DEFAULT 'QUEUED', progress int DEFAULT 0, reason varchar(500),
 attempt char(36), lease datetime(6), attempts int DEFAULT 0,
 FOREIGN KEY(version_id) REFERENCES document_version(id), INDEX(stage,lease)
);
CREATE TABLE outbox_event (
 id char(36) PRIMARY KEY, job char(36) UNIQUE NOT NULL, delivered boolean DEFAULT false,
 available datetime(6) DEFAULT CURRENT_TIMESTAMP(6), FOREIGN KEY(job) REFERENCES build_job(id)
);
CREATE TABLE object_cleanup (
 object_key varchar(240) PRIMARY KEY, created timestamp DEFAULT CURRENT_TIMESTAMP, cleaned boolean DEFAULT false
);
CREATE TABLE build_batch (
 job char(36), attempt char(36), batch_no int, digest char(64) NOT NULL, ids json NOT NULL,
 PRIMARY KEY(job,attempt,batch_no), FOREIGN KEY(job) REFERENCES build_job(id)
);
CREATE TABLE request_key (
 actor varchar(100), operation varchar(100), token varchar(128) COLLATE utf8mb4_bin,
 digest char(64) NOT NULL, result_id char(36) NOT NULL, PRIMARY KEY(actor,operation,token)
);
CREATE TABLE conversation (
 id char(36) PRIMARY KEY, actor varchar(100) NOT NULL, created timestamp(6) DEFAULT CURRENT_TIMESTAMP(6),
 FOREIGN KEY(actor) REFERENCES member_account(id)
);
CREATE TABLE agent_run (
 id char(36) PRIMARY KEY, conversation_id char(36) NOT NULL, trace char(36) NOT NULL, grant_ref char(36) NOT NULL,
 deadline datetime(6) NOT NULL, terminal boolean DEFAULT false, created timestamp(6) DEFAULT CURRENT_TIMESTAMP(6),
 FOREIGN KEY(conversation_id) REFERENCES conversation(id)
);
CREATE TABLE message (
 run_id char(36), author varchar(16), body text NOT NULL, PRIMARY KEY(run_id,author),
 FOREIGN KEY(run_id) REFERENCES agent_run(id)
);
CREATE TABLE citation (
 id char(36) PRIMARY KEY, run_id char(36) NOT NULL, version_id char(36) NOT NULL, page_no int NOT NULL,
 heading varchar(500) NOT NULL, excerpt text NOT NULL, selected boolean DEFAULT false,
 FOREIGN KEY(run_id) REFERENCES agent_run(id), FOREIGN KEY(version_id) REFERENCES document_version(id)
);
CREATE TABLE run_event (
 run_id char(36), seq int, kind varchar(16) NOT NULL, payload json NOT NULL,
 PRIMARY KEY(run_id,seq), FOREIGN KEY(run_id) REFERENCES agent_run(id)
);
