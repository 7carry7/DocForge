package io.docforge;

import static io.docforge.Core.*;

import com.fasterxml.jackson.databind.JsonNode;
import io.minio.GetPresignedObjectUrlArgs;
import io.minio.http.Method;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.TimeUnit;
import org.springframework.amqp.core.*;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.*;
import org.springframework.context.annotation.Profile;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;

@Profile("m1")
@RestController
@RequestMapping("/internal/jobs/{job}")
class Builds {
  private final Core c;
  private final SearchIndex index;
  private final RabbitTemplate broker;
  private final RabbitAdmin admin;
  private static final List<String> STAGES =
      List.of("PARSING", "CHUNKING", "VALIDATING", "INDEXING");
  private static final String JOIN =
      """
      from build_job j join document_version v on v.id=j.version_id join document d on d.id=v.doc
      """;

  Builds(Core c, SearchIndex index, RabbitTemplate broker) {
    this.c = c;
    this.index = index;
    this.broker = broker;
    this.admin = new RabbitAdmin(broker.getConnectionFactory());
  }

  @Scheduled(fixedDelay = 1200)
  void dispatch() {
    var rows =
        c.db.queryForList(
            "select o.id,j.id job,j.version_id,j.trace "
                + JOIN
                + """
                  join outbox_event o on o.job=j.id where not o.delivered and o.available<=now(6)
                  and j.stage='QUEUED' and d.tenant_id like ? limit 25
                  """,
            c.space + "-%");
    if (rows.isEmpty()) return;
    try {
      var exchange = new DirectExchange(c.queue);
      var queue = new org.springframework.amqp.core.Queue(c.queue, true);
      admin.declareExchange(exchange);
      admin.declareQueue(queue);
      admin.declareBinding(
          BindingBuilder.bind(queue).to(exchange).with("document.build.requested"));
      for (var r : rows) {
        var body =
            Map.of(
                "eventId",
                r.get("id"),
                "jobId",
                r.get("job"),
                "versionId",
                r.get("version_id"),
                "traceId",
                r.get("trace"),
                "schemaVersion",
                "1");
        var ack = new CorrelationData(id());
        broker.convertAndSend(c.queue, "document.build.requested", c.encode(body), ack);
        if (ack.getFuture().get(5, TimeUnit.SECONDS).isAck() && ack.getReturned() == null)
          c.db.update(
              "update outbox_event set delivered=true where id=? and available<=now(6)",
              r.get("id"));
      }
    } catch (Exception ex) {
      System.err.println("Outbox pending: " + ex.getClass().getSimpleName());
    }
  }

  @Scheduled(fixedDelay = 3000)
  @Transactional
  void recover() {
    for (var r :
        c.db.queryForList(
            "select j.id,j.attempts "
                + JOIN
                + """
                  where j.lease<now(6) and d.tenant_id like ? limit 20 for update skip locked
                  """,
            c.space + "-%")) retry((String) r.get("id"), (int) r.get("attempts"), "LEASE_EXPIRED");
  }

  private void retry(String job, int attempts, String reason) {
    if (attempts >= 3) {
      c.db.update(
          "update build_job set stage='FAILED',reason=?,lease=null where id=?", reason, job);
      return;
    }
    c.db.update(
        "update build_job set"
            + " stage='QUEUED',queued_at=now(6),reason=?,lease=null,attempt=null,progress=0 where"
            + " id=?",
        reason,
        job);
    c.db.update(
        "update outbox_event set delivered=false,available=timestampadd(second,?,now(6)) where"
            + " job=?",
        attempts == 1 ? 5 : 15,
        job);
  }

  private Map<String, Object> lock(String auth, String job, JsonNode body, boolean initial) {
    c.service(auth, true);
    var r =
        c.row(
            "select j.*,j.lease>now(6)"
                + " active,v.object_key,v.original_name,v.valid_from,v.valid_until,v.revision_no,v.doc,v.pages,d.target,d.tenant_id"
                + " "
                + JOIN
                + " where j.id=? and j.version_id=? and d.tenant_id like ? for update",
            job,
            required(body, "versionId"),
            c.space + "-%");
    if (initial) check("QUEUED".equals(r.get("stage")), 409, "STALE_ATTEMPT");
    else
      check(
          required(body, "attemptId").equals(r.get("attempt"))
              && "1".equals(String.valueOf(r.get("active"))),
          409,
          "STALE_ATTEMPT");
    return r;
  }

  @PostMapping("/claim")
  @Transactional(rollbackFor = Exception.class)
  Object claim(
      @RequestHeader("Authorization") String auth,
      @PathVariable String job,
      @RequestBody JsonNode body)
      throws Exception {
    valid(job.equals(required(body, "jobId")));
    boolean initial = !body.has("attemptId");
    var r = lock(auth, job, body, initial);
    if (initial && body.has("traceId")) {
      check(required(body, "traceId").equals(r.get("trace")), 409, "STALE_ATTEMPT");
      check(
          c.scalar("select id from outbox_event where job=? and available<=now(6)", job) != null,
          409,
          "RETRY_PENDING");
    }
    String attempt = initial ? id() : required(body, "attemptId");
    if (initial)
      c.db.update(
          """
update build_job set stage='PARSING',claimed_at=now(6),progress=10,attempts=attempts+1,attempt=?,reason=null where id=?
""",
          attempt,
          job);
    c.db.update("update build_job set lease=now(6)+interval 90 second where id=?", job);
    String url =
        c.minio.getPresignedObjectUrl(
            GetPresignedObjectUrlArgs.builder()
                .bucket(c.bucket)
                .object((String) r.get("object_key"))
                .method(Method.GET)
                .expiry(90)
                .build());
    return Map.of(
        "attemptId",
        attempt,
        "fileGrant",
        url,
        "expiresAt",
        Instant.now().plusSeconds(90),
        "revision",
        r.get("revision_no"),
        "validFrom",
        Objects.toString(r.get("valid_from"), ""),
        "validUntil",
        Objects.toString(r.get("valid_until"), ""),
        "filename",
        r.get("original_name"));
  }

  @PostMapping("/progress")
  @Transactional
  Object progress(
      @RequestHeader("Authorization") String auth,
      @PathVariable String job,
      @RequestBody JsonNode body) {
    var r = lock(auth, job, body, false);
    String stage = required(body, "stage"), reason = body.path("reason").asText("");
    int percent = body.path("progress").asInt(-1);
    valid(percent >= 0 && percent < 100 && reason.length() <= 500);
    if (stage.equals("RETRY")) retry(job, (int) r.get("attempts"), reason);
    else if (Set.of("FAILED", "NEEDS_REVIEW").contains(stage)) {
      valid(!reason.isBlank());
      c.db.update(
          "update build_job set stage=?,reason=?,lease=null where id=?", stage, reason, job);
    } else {
      int next = STAGES.indexOf(stage), prev = STAGES.indexOf(r.get("stage"));
      valid(next >= prev && next <= prev + 1 && percent >= (int) r.get("progress"));
      if (stage.equals("CHUNKING")) {
        int pages = body.path("pages").asInt();
        valid(pages > 0 && pages <= 10000);
        c.db.update("update document_version set pages=? where id=?", pages, r.get("version_id"));
      }
      c.db.update("update build_job set stage=?,progress=? where id=?", stage, percent, job);
    }
    return Map.of("accepted", true);
  }

  @PutMapping("/batches/{batch}")
  @Transactional(rollbackFor = Exception.class)
  Object batch(
      @RequestHeader("Authorization") String auth,
      @PathVariable String job,
      @PathVariable int batch,
      @RequestBody JsonNode body)
      throws Exception {
    var r = lock(auth, job, body, false);
    var chunks = body.path("chunks");
    valid(
        "INDEXING".equals(r.get("stage"))
            && batch >= 0
            && chunks.isArray()
            && chunks.size() > 0
            && chunks.size() <= 100);
    var ids = new ArrayList<String>();
    for (var chunk : chunks) {
      var loc = chunk.path("location");
      int page = loc.path("page").asInt();
      String text = required(chunk, "text"), key = required(chunk, "chunkId");
      valid(
          page > 0
              && page <= (int) r.get("pages")
              && required(loc, "heading").length() <= 500
              && key.matches("[a-f0-9]{64}")
              && text.length() <= 10000);
      ids.add(key);
    }
    String attempt = required(body, "attemptId"), digest = hash(c.encode(chunks));
    valid(digest.equals(required(body, "digest")));
    var old =
        c.scalar(
            "select digest from build_batch where job=? and attempt=? and batch_no=?",
            job,
            attempt,
            batch);
    if (old != null) check(digest.equals(old), 409, "IDEMPOTENCY_CONFLICT");
    else {
      index.write((String) r.get("tenant_id"), required(body, "versionId"), attempt, chunks);
      c.db.update(
          "insert into build_batch values(?,?,?,?,?)", job, attempt, batch, digest, c.encode(ids));
    }
    return Map.of("accepted", true);
  }

  @PostMapping("/complete")
  @Transactional(rollbackFor = Exception.class)
  Object complete(
      @RequestHeader("Authorization") String auth,
      @PathVariable String job,
      @RequestBody JsonNode body)
      throws Exception {
    var r = lock(auth, job, body, false);
    String attempt = required(body, "attemptId"), version = required(body, "versionId");
    check("INDEXING".equals(r.get("stage")), 409, "STALE_ATTEMPT");
    var ids = new ArrayList<String>();
    int n = 0;
    for (var batch :
        c.db.queryForList(
            "select * from build_batch where job=? and attempt=? order by batch_no",
            job,
            attempt)) {
      check((int) batch.get("batch_no") == n++, 409, "INCOMPLETE_BATCH");
      for (var k : c.parse((String) batch.get("ids"))) ids.add(k.asText());
    }
    check(
        !ids.isEmpty()
            && new HashSet<>(ids).size() == ids.size()
            && c.json.valueToTree(ids).equals(body.get("chunkIds"))
            && hash(String.join(",", ids)).equals(required(body, "digest")),
        409,
        "INCOMPLETE_BATCH");
    index.verify(attempt, ids);
    if (!version.equals(r.get("target"))) {
      c.db.update(
          "update build_job set stage='FAILED',reason='SUPERSEDED',lease=null where id=?", job);
      return Map.of("stage", "FAILED");
    }
    c.db.update("update document_version set published_attempt=? where id=?", attempt, version);
    c.db.update(
        "update document set published=? where id=? and target=?", version, r.get("doc"), version);
    c.db.update(
        "update build_job set stage='PUBLISHED',finished_at=now(6),progress=100,lease=null where"
            + " id=?",
        job);
    return Map.of("stage", "PUBLISHED");
  }
}
