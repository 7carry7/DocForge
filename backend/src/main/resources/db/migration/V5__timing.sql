ALTER TABLE build_job
  ADD queued_at datetime(6) DEFAULT CURRENT_TIMESTAMP(6),
  ADD claimed_at datetime(6),
  ADD finished_at datetime(6);
ALTER TABLE agent_run ADD finished_at datetime(6);
CREATE INDEX version_object ON document_version(object_key);
CREATE INDEX run_active ON agent_run(conversation_id,terminal);
