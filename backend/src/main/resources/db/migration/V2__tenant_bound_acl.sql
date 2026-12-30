ALTER TABLE knowledge_base ADD UNIQUE KEY kb_tenant (tenant_id,id);
ALTER TABLE document
  ADD UNIQUE KEY doc_tenant (tenant_id,id),
  ADD CONSTRAINT doc_kb_tenant FOREIGN KEY (tenant_id,kb) REFERENCES knowledge_base(tenant_id,id);
ALTER TABLE member_account ADD UNIQUE KEY member_tenant (tenant_id,id);

ALTER TABLE document_acl ADD COLUMN tenant_id varchar(80);
UPDATE document_acl a JOIN document d ON d.id=a.doc SET a.tenant_id=d.tenant_id;
ALTER TABLE document_acl
  MODIFY tenant_id varchar(80) NOT NULL,
  ADD CONSTRAINT acl_doc_tenant FOREIGN KEY (tenant_id,doc) REFERENCES document(tenant_id,id),
  ADD CONSTRAINT acl_actor_tenant FOREIGN KEY (tenant_id,actor) REFERENCES member_account(tenant_id,id);
