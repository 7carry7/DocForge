package io.docforge;

import static io.docforge.Core.*;

import io.minio.*;
import jakarta.servlet.http.HttpSession;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.util.*;
import java.util.zip.ZipInputStream;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

@Profile("m1")
@RestController
@RequestMapping("/api")
class Documents {
  private final Core c;

  Documents(Core c) {
    this.c = c;
  }

  private static final String JOB =
      """
      select d.id documentId,d.title,d.published publishedVersion,d.kb knowledgeBaseId,
      j.id jobId,j.version_id versionId,j.stage,j.progress,j.reason,j.trace traceId,
      (j.stage='FAILED') retryable from document d join document_version v on d.id=v.doc
      join build_job j on j.version_id=v.id join document_acl a on d.id=a.doc
      where d.tenant_id=? and a.actor=?
      """;

  @GetMapping("/documents")
  Object list(HttpSession session) {
    var u = c.current(session);
    var docs =
        c.db.queryForList(JOB + " and v.id=d.target order by d.created desc", u.tenant(), u.id());
    docs.forEach(this::normalize);
    return Map.of(
        "documents", docs, "documentIds", docs.stream().map(d -> d.get("documentId")).toList());
  }

  @GetMapping("/jobs/{job}")
  Object job(@PathVariable String job, HttpSession session) {
    var u = c.current(session);
    var row = c.row(JOB + " and j.id=?", u.tenant(), u.id(), job);
    normalize(row);
    return row;
  }

  @PostMapping("/jobs/{job}/retry")
  @ResponseStatus(HttpStatus.ACCEPTED)
  Object retry(@PathVariable String job, HttpSession session) {
    User user = c.current(session);
    user.admin();
    return c.tx.execute(
        status -> {
          var row =
              c.row(
                  JOB + " and j.id=? and d.target=v.id for update", user.tenant(), user.id(), job);
          check(Set.of("FAILED", "NEEDS_REVIEW").contains(row.get("stage")), 409, "STALE_ATTEMPT");
          c.db.update(
              "update build_job set"
                  + " stage='QUEUED',queued_at=now(6),claimed_at=null,finished_at=null,progress=0,attempts=0,attempt=null,lease=null,reason=null,trace=?"
                  + " where id=?",
              id(),
              job);
          check(
              c.db.update(
                      "update outbox_event set delivered=false,available=now(6) where job=?", job)
                  == 1,
              409,
              "STALE_ATTEMPT");
          return job(job, session);
        });
  }

  private void normalize(Map<String, Object> row) {
    row.put("retryable", Set.of("FAILED", "NEEDS_REVIEW").contains(row.get("stage")));
    if (row.get("reason") == null) row.remove("reason");
  }

  record Upload(
      User user,
      String token,
      String target,
      String group,
      String kb,
      String name,
      String validFrom,
      String validUntil,
      int revision,
      String fingerprint,
      String digest) {}

  static String contentType(String ext, byte[] bytes) {
    if (ext.equals(".pdf")) {
      valid(bytes.length > 5 && Arrays.equals(bytes, 0, 5, "%PDF-".getBytes(), 0, 5));
      return "application/pdf";
    }
    boolean word = ext.equals(".docx");
    valid(word || ext.equals(".xlsx"));
    var entries = new HashSet<String>();
    try (var zip = new ZipInputStream(new ByteArrayInputStream(bytes))) {
      long remaining = 64L << 20;
      byte[] buf = new byte[8192];
      for (var entry = zip.getNextEntry(); entry != null; entry = zip.getNextEntry()) {
        String path = entry.getName();
        valid(entries.size() < 2048 && entries.add(path) && !path.endsWith("vbaProject.bin"));
        int count;
        while ((count = zip.read(buf)) != -1) {
          remaining -= count;
          valid(remaining >= 0);
        }
      }
    } catch (IOException | IllegalArgumentException e) {
      valid(false);
    }
    valid(
        entries.contains("[Content_Types].xml")
            && entries.contains("_rels/.rels")
            && entries.contains(word ? "word/document.xml" : "xl/workbook.xml"));
    return "application/vnd.openxmlformats-officedocument."
        + (word ? "wordprocessingml.document" : "spreadsheetml.sheet");
  }

  @PostMapping("/documents")
  @ResponseStatus(HttpStatus.ACCEPTED)
  Object upload(
      @RequestParam MultipartFile file,
      @RequestHeader("Idempotency-Key") String token,
      @RequestParam(required = false) String documentId,
      @RequestParam(required = false) String knowledgeBaseId,
      @RequestParam(defaultValue = "") String validFrom,
      @RequestParam(defaultValue = "") String validUntil,
      @RequestParam(defaultValue = "1") int revision,
      @RequestParam(defaultValue = "standard") String audience,
      HttpSession session)
      throws Exception {
    User u = c.current(session);
    u.admin();
    String name = Objects.toString(file.getOriginalFilename(), "");
    valid(name.length() <= 240 && name.lastIndexOf('.') > 0 && !file.isEmpty());
    String group = u.audienceGroup(audience);
    check(file.getSize() <= 25L * 1024 * 1024, 413, "FILE_TOO_LARGE");
    byte[] bytes = file.getBytes();
    String ext = name.substring(name.lastIndexOf('.')).toLowerCase(Locale.ROOT);
    String mime = contentType(ext, bytes);
    try {
      if (!validFrom.isEmpty()) java.time.LocalDate.parse(validFrom);
      if (!validUntil.isEmpty()) java.time.LocalDate.parse(validUntil);
    } catch (java.time.DateTimeException ex) {
      valid(false);
    }
    valid(revision > 0 && (validUntil.isEmpty() || validFrom.compareTo(validUntil) < 0));
    String sha =
        validFrom.isEmpty() && validUntil.isEmpty() && revision == 1
            ? sha(bytes)
            : hash(c.encode(List.of(sha(bytes), validFrom, validUntil, revision)));
    var input =
        new Upload(
            u,
            token,
            documentId,
            group,
            knowledgeBaseId,
            name,
            validFrom,
            validUntil,
            revision,
            sha,
            hash(c.encode(Arrays.asList(documentId, knowledgeBaseId, name, sha, group))));
    if (documentId != null) c.readable(u, documentId);
    String replay = c.replay(u.id(), "upload", token, input.digest());
    if (replay != null) return job(replay, session);
    String object = c.space + "/" + id() + ext;
    if (!c.minio.bucketExists(BucketExistsArgs.builder().bucket(c.bucket).build())) {
      synchronized (this) {
        if (!c.minio.bucketExists(BucketExistsArgs.builder().bucket(c.bucket).build()))
          c.minio.makeBucket(MakeBucketArgs.builder().bucket(c.bucket).build());
      }
    }
    // Reserve cleanup before I/O so crashes and database rollbacks both leave a durable marker.
    c.db.update("insert into object_cleanup(object_key) values(?)", object);
    c.minio.putObject(
        PutObjectArgs.builder().bucket(c.bucket).object(object).stream(
                new ByteArrayInputStream(bytes), bytes.length, -1)
            .contentType(mime)
            .build());
    var result = c.tx.execute(status -> register(input, object));
    return job(result, session);
  }

  private String register(Upload in, String object) {
    User u = in.user();
    visible(
        c.scalar(
                "select object_key from object_cleanup where object_key=? and not cleaned for"
                    + " update",
                object)
            != null);
    String kb = c.defaultKnowledgeBase(u);
    var replay = c.replay(u.id(), "upload", in.token(), in.digest());
    if (replay != null) return replay;
    visible(in.kb() == null || kb.equals(in.kb()));
    String doc = in.target();
    if (doc == null)
      doc = c.scalar("select id from document where kb=? and binary title=?", kb, in.name());
    if (doc != null) c.readable(u, doc);
    String job =
        c.scalar(
            """
            select j.id from build_job j join document_version v on v.id=j.version_id
            where v.doc=? and v.fingerprint=?
            """,
            doc,
            in.fingerprint());
    if (job == null) {
      check(doc == null || in.target() != null, 409, "TARGET_REQUIRED");
      String version = id();
      if (doc == null) {
        doc = id();
        c.db.update(
            "insert into document(id,tenant_id,kb,title,target) values(?,?,?,?,?)",
            doc,
            u.tenant(),
            kb,
            in.name(),
            version);
        c.initializeAcl(u, doc, in.group());
      } else c.db.update("update document set target=? where id=?", version, doc);
      c.db.update(
          "insert into"
              + " document_version(id,doc,fingerprint,object_key,original_name,valid_from,valid_until,revision_no)"
              + " values(?,?,?,?,?,nullif(?,''),nullif(?,''),?)",
          version,
          doc,
          in.fingerprint(),
          object,
          in.name(),
          in.validFrom(),
          in.validUntil(),
          in.revision());
      job = id();
      c.db.update("insert into build_job(id,version_id,trace) values(?,?,?)", job, version, id());
      c.db.update("insert into outbox_event(id,job) values(?,?)", id(), job);
      c.db.update("delete from object_cleanup where object_key=?", object);
    }
    c.db.update(
        "insert into request_key values(?,?,?,?,?)",
        u.id(),
        "upload",
        in.token(),
        in.digest(),
        job);
    return job;
  }

  @org.springframework.scheduling.annotation.Scheduled(fixedDelay = 60000)
  @org.springframework.transaction.annotation.Transactional(rollbackFor = Exception.class)
  void cleanup() throws Exception {
    for (String key :
        c.db.queryForList(
            """
select object_key from object_cleanup where not cleaned and created<now()-interval 1 hour
and object_key like ? and not exists
(select 1 from document_version v where v.object_key=object_cleanup.object_key)
limit 50 for update skip locked
""",
            String.class,
            c.space + "/%")) {
      c.minio.removeObject(RemoveObjectArgs.builder().bucket(c.bucket).object(key).build());
      c.db.update("update object_cleanup set cleaned=true where object_key=?", key);
    }
  }
}
