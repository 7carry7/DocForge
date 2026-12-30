CREATE TABLE travel_profile (
 actor varchar(100) PRIMARY KEY REFERENCES member_account(id), tenant_id varchar(80) NOT NULL,
 grade varchar(12), tools varchar(16) NOT NULL
);
CREATE TABLE travel_night (
 tenant_id varchar(80), actor varchar(100), trip varchar(32), city varchar(48) NOT NULL,
 night date, paid decimal(12,2) NOT NULL CHECK(paid>=0), PRIMARY KEY(tenant_id,actor,trip,night)
);
CREATE TABLE travel_claim (
 tenant_id varchar(80), actor varchar(100), trip varchar(32), claim_id varchar(32),
 lodging decimal(12,2) NOT NULL CHECK(lodging>=0), transport decimal(12,2) NOT NULL,
 PRIMARY KEY(tenant_id,actor,trip,claim_id)
);
CREATE TABLE lodging_rule (
 tenant_id varchar(80), rule_id varchar(32), city varchar(48) NOT NULL, tier varchar(12) NOT NULL,
 starts date NOT NULL, ends date, cap decimal(12,2) NOT NULL CHECK(cap>=0),
 policy varchar(16) NOT NULL, attachment varchar(16) NOT NULL, PRIMARY KEY(tenant_id,rule_id)
);
CREATE TABLE tool_call (
 id char(36) PRIMARY KEY, run_id char(36) NOT NULL REFERENCES agent_run(id),
 tool varchar(40) NOT NULL, status varchar(32) NOT NULL, created timestamp(6) DEFAULT CURRENT_TIMESTAMP(6),
 INDEX(run_id)
);
CREATE TABLE tool_result (
 id char(36) PRIMARY KEY, body json NOT NULL, FOREIGN KEY(id) REFERENCES tool_call(id)
);
CREATE TABLE agent_trace (
 run_id char(36) PRIMARY KEY, timeline json NOT NULL, FOREIGN KEY(run_id) REFERENCES agent_run(id)
);
