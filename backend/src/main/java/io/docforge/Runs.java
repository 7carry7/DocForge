package io.docforge;

import static io.docforge.Core.*;
import static java.util.Map.of;

import com.fasterxml.jackson.databind.JsonNode;
import io.minio.GetObjectArgs;
import jakarta.servlet.http.HttpSession;
import java.net.URI;
import java.net.http.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.context.annotation.Profile;
import org.springframework.http.MediaType;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@Profile("m1")
@RestController
class Runs {
  private final Core c;
  private final SearchIndex index;
  private final HttpClient http = HttpClient.newHttpClient();
  private static final String OWNER =
      """
      from agent_run r join conversation cv on cv.id=r.conversation_id
      """;
  private static final String CITATIONS =
      """
      from citation e join document_version v on e.version_id=v.id
      join document d on d.id=v.doc join document_acl a on a.doc=d.id
      join agent_run r on r.id=e.run_id join conversation cv on cv.id=r.conversation_id
      where cv.actor=a.actor and a.actor=? and d.tenant_id=? and d.published=e.version_id
      """;

  Runs(Core c, SearchIndex index) {
    this.c = c;
    this.index = index;
  }

  @PostMapping("/api/conversations")
  Object create(HttpSession session) {
    var u = c.current(session);
    String conversation = id();
    c.db.update("insert into conversation(id,actor) values(?,?)", conversation, u.id());
    return of("conversationId", conversation);
  }

  @GetMapping("/api/conversations")
  Object conversations(HttpSession session) {
    return c.db.queryForList(
        "select id conversationId from conversation where actor=? order by created desc",
        c.current(session).id());
  }

  private boolean authorized(User u, String run) {
    var owner = c.scalar("select cv.actor " + OWNER + " where r.id=? and cv.actor=?", run, u.id());
    if (owner == null) return false;
    var selected = c.scalar("select count(*) from citation where run_id=? and selected", run);
    return selected.equals(
        c.scalar(
            "select count(*) " + CITATIONS + " and r.id=? and e.selected",
            u.id(),
            u.tenant(),
            run));
  }

  @GetMapping("/api/conversations/{conversation}")
  Object history(@PathVariable String conversation, HttpSession session) {
    var user = c.current(session);
    visible(
        c.scalar("select id from conversation where id=? and actor=?", conversation, user.id())
            != null);
    var rows =
        c.db.queryForList(
            """
select r.id runId,r.trace traceId,m.body question,r.terminal from agent_run r
join message m on r.id=m.run_id where m.author='user' and conversation_id=? order by r.created
""",
            conversation);
    for (var row : rows) {
      var run = (String) row.get("runId");
      if (!authorized(user, run)) {
        row.remove("question");
        row.put("restricted", true);
      } else {
        var frames = events(run, 0);
        if (authorized(user, run)) row.put("events", frames);
        else {
          row.remove("question");
          row.put("restricted", true);
        }
      }
    }
    return rows;
  }

  @PostMapping("/api/conversations/{conversation}/runs")
  Object ask(
      @PathVariable String conversation,
      @RequestHeader("Idempotency-Key") String token,
      @RequestBody JsonNode body,
      HttpSession session) {
    var user = c.current(session);
    var question = required(body, "question");
    valid(question.length() <= 1500);
    String run = id(), trace = id(), grant = id();
    var result =
        c.tx.execute(
            status -> {
              c.row(
                  "select id from conversation where id=? and actor=? for update",
                  conversation,
                  user.id());
              String digest = hash(question), op = "run/" + conversation;
              String prior = c.replay(user.id(), op, token, digest);
              if (prior != null)
                return of(
                    "runId",
                    prior,
                    "traceId",
                    c.scalar("select trace from agent_run where id=?", prior));
              c.db.update(
                  """
                  insert into agent_run(id,conversation_id,trace,grant_ref,deadline)
                  values(?,?,?,?,now(6)+interval 60 second)
                  """,
                  run,
                  conversation,
                  trace,
                  grant);
              c.db.update("insert into message values(?,'user',?)", run, question);
              c.db.update(
                  "insert into request_key values(?,?,?,?,?)", user.id(), op, token, digest, run);
              append(run, 1, "progress", of("stage", "search"));
              return of("runId", run, "traceId", trace);
            });
    if (run.equals(result.get("runId")))
      CompletableFuture.runAsync(() -> execute(user, run, trace, grant, question));
    return result;
  }

  @PostMapping("/internal/search")
  @Transactional(rollbackFor = Exception.class)
  Object search(@RequestHeader("Authorization") String auth, @RequestBody JsonNode body)
      throws Exception {
    c.service(auth, false);
    String run = required(body, "runId");
    var owner =
        c.scalar(
            "select cv.actor "
                + OWNER
                + """
where r.id=? and r.trace=? and r.grant_ref=? and not terminal and deadline>now(6) for update
""",
            run,
            required(body, "traceId"),
            required(body, "grantRef"));
    visible(owner != null);
    User user = c.user(owner);
    var results = retrieve(user, run, required(body, "query"), body);
    return of(
        "evidence",
        results,
        "evidenceIds",
        results.stream().map(e -> e.get("evidenceId")).toList());
  }

  private List<JsonNode> ranked(User user, String query, JsonNode body) throws Exception {
    java.time.LocalDate date = java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai"));
    if (body.hasNonNull("asOf")) {
      try {
        date = java.time.LocalDate.parse(required(body, "asOf"));
      } catch (java.time.DateTimeException ex) {
        valid(false);
      }
    }
    valid(query.length() <= 2000);
    var hits = index.search(user, query, body.path("embedding").asText(""), date);
    for (var hit : hits) {
      var doc =
          c.scalar(
              "select d.id from document d join document_version v on d.published=v.id "
                  + "where v.id=? and v.published_attempt=? and d.tenant_id=?",
              required(hit, "version"),
              required(hit, "attempt"),
              user.tenant());
      visible(doc != null);
      c.readable(user, doc);
    }
    return hits;
  }

  @PostMapping("/api/documents/{doc}/vectors")
  Object backfill(@PathVariable String doc, HttpSession session, @RequestBody JsonNode body)
      throws Exception {
    return index.missing(c.current(session), doc, body.get("updates"));
  }

  @PostMapping("/api/retrieval")
  Object inspect(HttpSession session, @RequestBody JsonNode body) throws Exception {
    return ranked(c.current(session), required(body, "query"), body);
  }

  private List<Map<String, Object>> retrieve(User user, String run, String query, JsonNode body)
      throws Exception {
    var evidence = new ArrayList<Map<String, Object>>();
    var hits = ranked(user, query, body);
    c.db.update(
        "replace into retrieval_trace(run_id,ranks) values(?,?)",
        run,
        c.encode(
            hits.stream()
                .map(
                    h ->
                        of(
                            "id",
                            required(h, "chunkId"),
                            "bm25",
                            h.path("bm25Rank").asInt(),
                            "vector",
                            h.path("vectorRank").asInt()))
                .toList()));
    for (var hit : hits.stream().limit(12).toList()) {
      String version = required(hit, "version");
      var doc =
          c.scalar(
              """
              select d.id from document d join document_version v on d.published=v.id
              where v.id=? and v.published_attempt=? and d.tenant_id=?
              """,
              version,
              required(hit, "attempt"),
              user.tenant());
      if (doc == null) continue;
      c.readable(user, doc);
      var loc = hit.path("location");
      String key = id(), text = required(hit, "text");
      c.db.update(
          """
insert into citation(id,run_id,version_id,page_no,heading,excerpt,source_location) values(?,?,?,?,?,?,?)
""",
          key,
          run,
          version,
          loc.path("page").asInt(),
          required(loc, "heading"),
          text,
          c.encode(loc));
      evidence.add(of("evidenceId", key, "text", text, "location", loc));
    }
    return evidence;
  }

  private void execute(User user, String run, String trace, String grant, String question) {
    var body =
        of(
            "runId",
            run,
            "traceId",
            trace,
            "grantRef",
            grant,
            "question",
            question,
            "context",
            of("language", "zh"),
            "deadline",
            Instant.now().plusSeconds(55).toString());
    try {
      var req =
          HttpRequest.newBuilder(URI.create("http://127.0.0.1:8000/internal/runs/stream"))
              .timeout(Duration.ofSeconds(52))
              .header("Authorization", "Bearer " + c.aiKey)
              .header("Content-Type", "application/json")
              .POST(HttpRequest.BodyPublishers.ofString(c.encode(body)))
              .build();
      var response = http.send(req, HttpResponse.BodyHandlers.ofString());
      if (response.statusCode() != 200) throw new java.io.IOException();
      String data =
          response
              .body()
              .lines()
              .filter(line -> line.startsWith("data: "))
              .reduce((a, b) -> b)
              .orElseThrow();
      var answer = c.parse(data.substring(6));
      if (answer.has("error")) {
        fail(run, "INVALID_CITATION");
        return;
      }
      finish(
          user,
          run,
          answer.path("evidenceId").asText(""),
          answer.path("answer").asText(""),
          false,
          answer.path("notice").asText(""));
    } catch (Problem e) {
      fail(run, "INVALID_CITATION");
    } catch (Exception e) {
      try {
        var hits = retrieve(user, run, question, c.json.createObjectNode());
        finish(
            user,
            run,
            hits.isEmpty() ? "" : hits.get(0).get("evidenceId").toString(),
            "",
            true,
            "");
      } catch (Exception unavailable) {
        fail(run, "UNAVAILABLE");
      }
    }
  }

  private boolean open(String run) {
    return c.scalar("select id from agent_run where id=? and not terminal for update", run) != null;
  }

  private void finish(
      User u, String run, String citation, String answer, boolean fallback, String notice) {
    c.tx.executeWithoutResult(
        tx -> {
          if (!open(run)) return;
          visible(c.scalar("select id from agent_run where id=? and deadline>now(6)", run) != null);
          int seq = 2;
          String output;
          if (fallback) append(run, seq++, "degraded", of("reason", "GENERATION_UNAVAILABLE"));
          if (!citation.isEmpty()) {
            String source =
                c.scalar(
                    "select e.excerpt " + CITATIONS + " and r.id=? and e.id=? for update",
                    u.id(),
                    u.tenant(),
                    run,
                    citation);
            verifyCitation(source, answer, fallback);
            c.db.update("update citation set selected=true where id=?", citation);
            append(run, seq++, "citation", of("evidenceId", citation));
            output = fallback ? "未生成答案，仅展示关键词检索原文。" : answer;
          } else {
            valid(answer.isEmpty());
            output =
                switch (notice) {
                  case "NEED_TIER" -> "请提供适用的住宿档位，以便核对限额。";
                  case "CONFLICT" -> "有效资料中的限额存在冲突，请先核实适用通知。";
                  default -> fallback ? "未生成答案，未找到相关原文。" : "现有资料缺少依据，无法回答。";
                };
          }
          c.db.update("insert into message values(?,'assistant',?)", run, output);
          append(run, seq++, "answer", of("text", output, "verified", true));
          append(run, seq, "done", of());
          c.db.update("update agent_run set terminal=true where id=?", run);
        });
  }

  static void verifyCitation(String source, String answer, boolean fallback) {
    // Only a selected, currently authorized source may support an extractive answer.
    check(
        source != null
            && (fallback ? answer.isEmpty() : !answer.isBlank() && source.contains(answer)),
        409,
        "INVALID_CITATION");
  }

  private void fail(String run, String code) {
    c.tx.executeWithoutResult(
        tx -> {
          if (!open(run)) return;
          append(
              run,
              2,
              "error",
              of(
                  "code",
                  code,
                  "message",
                  "本次无法核实，请重试。",
                  "retryable",
                  true,
                  "traceId",
                  c.scalar("select trace from agent_run where id=?", run)));
          c.db.update("update agent_run set terminal=true where id=?", run);
        });
  }

  @Scheduled(fixedDelay = 5000)
  void expired() {
    for (String run :
        c.db.queryForList(
            "select r.id "
                + OWNER
                + " where not r.terminal and deadline<=now(6) and cv.actor like ?",
            String.class,
            c.space + "-%")) fail(run, "TIMEOUT");
  }

  private void append(String run, int seq, String kind, Object data) {
    c.db.update(
        "insert into run_event values(?,?,?,?)",
        run,
        seq,
        kind,
        c.encode(of("runId", run, "seq", seq, "type", kind, "data", data)));
  }

  private List<JsonNode> events(String run, int after) {
    return c
        .db
        .queryForList(
            "select payload from run_event where run_id=? and seq>? order by seq",
            String.class,
            run,
            after)
        .stream()
        .map(c::parse)
        .toList();
  }

  @GetMapping(value = "/api/runs/{run}/events", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
  SseEmitter stream(
      @PathVariable String run,
      @RequestHeader(value = "Last-Event-ID", defaultValue = "0") int after,
      HttpSession session) {
    var user = c.current(session);
    visible(authorized(user, run));
    var emitter = new SseEmitter(65000L);
    CompletableFuture.runAsync(
        () -> {
          int last = after;
          try {
            for (int i = 0; i < 260; i++) {
              boolean done =
                  "1".equals(c.scalar("select terminal+0 from agent_run where id=?", run));
              var batch = events(run, last);
              if (!authorized(user, run) || !user.id().equals(session.getAttribute("actor"))) break;
              for (var e : batch) {
                last = e.path("seq").asInt();
                emitter.send(
                    SseEmitter.event().id("" + last).name(e.path("type").asText()).data(e));
              }
              if (done) break;
              if (i > 0 && i % 60 == 0) emitter.send(SseEmitter.event().comment("heartbeat"));
              Thread.sleep(250);
            }
            emitter.complete();
          } catch (Exception e) {
            emitter.completeWithError(e);
          }
        });
    return emitter;
  }

  private Map<String, Object> evidenceRow(User u, String evidence) {
    return c.row(
        "select e.*,d.title,v.object_key " + CITATIONS + " and e.selected and e.id=?",
        u.id(),
        u.tenant(),
        evidence);
  }

  @GetMapping("/api/evidence/{evidence}")
  Object evidence(@PathVariable String evidence, HttpSession session) {
    var r = evidenceRow(c.current(session), evidence);
    return of(
        "evidenceId",
        evidence,
        "versionId",
        r.get("version_id"),
        "summary",
        r.get("excerpt"),
        "title",
        r.get("title"),
        "location",
        r.get("source_location") != null
            ? c.parse((String) r.get("source_location"))
            : r.get("object_key").toString().endsWith(".pdf")
                ? of("page", r.get("page_no"), "heading", r.get("heading"))
                : of("heading", r.get("heading"), "kind", "office"));
  }

  @GetMapping(value = "/api/evidence/{evidence}/pdf", produces = MediaType.APPLICATION_PDF_VALUE)
  byte[] original(@PathVariable String evidence, HttpSession session) throws Exception {
    var r = evidenceRow(c.current(session), evidence);
    valid(r.get("object_key").toString().endsWith(".pdf"));
    try (var file =
        c.minio.getObject(
            GetObjectArgs.builder()
                .bucket(c.bucket)
                .object((String) r.get("object_key"))
                .build())) {
      return file.readAllBytes();
    }
  }
}
