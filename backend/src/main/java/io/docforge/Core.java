package io.docforge;

import com.fasterxml.jackson.databind.*;
import io.minio.MinioClient;
import jakarta.servlet.http.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.context.annotation.Profile;
import org.springframework.http.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.*;

@Profile("m1")
@EnableScheduling
@Component
class Core implements ApplicationRunner, WebMvcConfigurer {
  final JdbcTemplate db;
  final TransactionTemplate tx;
  final ObjectMapper json;
  final MinioClient minio;
  final BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
  final String space = env("DF_SPACE");
  final String bucket = "docforge-" + space;
  final String queue = "docforge." + space;
  final String workerKey = env("DF_WORKER_TOKEN"), aiKey = env("DF_AI_TOKEN");

  Core(JdbcTemplate db, TransactionTemplate tx, ObjectMapper json) {
    this.db = db;
    this.tx = tx;
    this.json = json;
    minio =
        MinioClient.builder()
            .endpoint("http://127.0.0.1:19000")
            .credentials("docforge", env("DF_PASSWORD"))
            .build();
  }

  static String env(String name) {
    return Objects.requireNonNull(System.getenv(name), name);
  }

  static String id() {
    return UUID.randomUUID().toString();
  }

  static String sha(byte[] data) {
    try {
      return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
    } catch (Exception e) {
      throw new IllegalStateException(e);
    }
  }

  static String hash(String value) {
    return sha(value.getBytes(StandardCharsets.UTF_8));
  }

  static class Problem extends RuntimeException {
    final int status;
    final String code;

    Problem(int status, String code) {
      super(code);
      this.status = status;
      this.code = code;
    }
  }

  static void check(boolean ok, int status, String code) {
    if (!ok) throw new Problem(status, code);
  }

  static void visible(boolean ok) {
    check(ok, 404, "NOT_FOUND");
  }

  static void valid(boolean ok) {
    check(ok, 400, "INVALID_INPUT");
  }

  static String required(JsonNode node, String field) {
    var value = node.path(field);
    valid(value.isTextual() && !value.asText().isBlank());
    return value.asText();
  }

  JsonNode parse(String s) {
    try {
      return json.readTree(s);
    } catch (Exception e) {
      throw new Problem(400, "INVALID_INPUT");
    }
  }

  String encode(Object o) {
    try {
      return json.writeValueAsString(o);
    } catch (Exception e) {
      throw new IllegalArgumentException(e);
    }
  }

  Map<String, Object> row(String sql, Object... args) {
    var rows = db.queryForList(sql, args);
    visible(!rows.isEmpty());
    return rows.get(0);
  }

  String scalar(String sql, Object... args) {
    return db.query(sql, rs -> rs.next() ? rs.getString(1) : null, args);
  }

  String replay(String actor, String op, String token, String fingerprint) {
    valid(token != null && token.matches("[!-~]{1,128}"));
    var rows =
        db.queryForList(
            "select * from request_key where actor=? and operation=? and token=?",
            actor,
            op,
            token);
    if (rows.isEmpty()) return null;
    check(fingerprint.equals(rows.get(0).get("digest")), 409, "IDEMPOTENCY_CONFLICT");
    return (String) rows.get(0).get("result_id");
  }

  public void run(ApplicationArguments args) {
    var passwords = parse(env("DF_ACCOUNTS"));
    for (var u : parse(env("DF_IDENTITIES"))) {
      String name = required(u, "id"), tenant = space + "-" + required(u, "tenant");
      db.update("insert ignore into tenant(id) values(?)", tenant);
      db.update(
          """
          insert into member_account values(?,?,?,?,?,?)
          on duplicate key update password_hash=values(password_hash)
          """,
          space + "-" + name,
          tenant,
          name,
          required(u, "role"),
          encode(u.get("groups")),
          encoder.encode(required(passwords, name)));
    }
    if (System.getenv("DF_BUSINESS") != null) Travel.seed(this);
  }

  record User(String id, String tenant, String name, String role) {
    String tenantId() {
      return tenant.substring(tenant.lastIndexOf('-') + 1);
    }

    String audienceGroup(String audience) {
      valid(Set.of("standard", "all").contains(audience));
      // B01 defines only the all-members audience for tenant B.
      return tenantId() + "-" + (tenantId().equals("B") ? "all" : audience);
    }

    void admin() {
      check(role.equals("admin"), 403, "FORBIDDEN");
    }

    Map<String, String> view() {
      return Map.of("memberId", name, "tenantId", tenantId(), "role", role);
    }
  }

  User user(String actor) {
    var m =
        row("select * from member_account where id=? and tenant_id like ?", actor, space + "-%");
    return new User(
        actor,
        (String) m.get("tenant_id"),
        (String) m.get("username"),
        (String) m.get("member_role"));
  }

  User current(HttpSession session) {
    var actor = (String) session.getAttribute("actor");
    check(actor != null, 401, "UNAUTHENTICATED");
    return user(actor);
  }

  // Lock before the first snapshot read, also serializing replay and version registration.
  String defaultKnowledgeBase(User u) {
    u.admin();
    row("select id from tenant where id=? for update", u.tenant());
    String kb = scalar("select id from knowledge_base where tenant_id=?", u.tenant());
    if (kb == null) {
      kb = id();
      db.update("insert into knowledge_base(id,tenant_id) values(?,?)", kb, u.tenant());
    }
    return kb;
  }

  void initializeAcl(User u, String doc, String group) {
    u.admin();
    db.update(
        """
        insert into document_acl(doc,actor,tenant_id)
        select ?,id,tenant_id from member_account
        where tenant_id=? and (member_role='admin' or json_contains(access_groups,json_quote(?)))
        """,
        doc,
        u.tenant(),
        group);
  }

  void readable(User u, String doc) {
    visible(
        scalar(
                """
                select d.id from document d join document_acl a on a.doc=d.id
                where d.tenant_id=? and d.id=? and a.actor=?
                """,
                u.tenant(),
                doc,
                u.id())
            != null);
  }

  public void addInterceptors(InterceptorRegistry registry) {
    registry.addInterceptor(
        new HandlerInterceptor() {
          public boolean preHandle(
              HttpServletRequest req, HttpServletResponse res, Object handler) {
            if (req.getRequestURI().startsWith("/mcp"))
              service(req.getHeader("Authorization"), false);
            res.setHeader("Cache-Control", "no-store");
            res.setHeader("X-Content-Type-Options", "nosniff");
            if (!Set.of("GET", "HEAD").contains(req.getMethod())
                && req.getRequestURI().startsWith("/api/"))
              check("1".equals(req.getHeader("X-DocForge")), 403, "FORBIDDEN");
            return true;
          }
        });
  }

  void service(String auth, boolean worker) {
    check(("Bearer " + (worker ? workerKey : aiKey)).equals(auth), 401, "UNAUTHENTICATED");
  }
}

@Profile("m1")
@RestControllerAdvice
class Errors {
  @ExceptionHandler(Exception.class)
  ResponseEntity<?> respond(Exception e) {
    var p =
        e instanceof Core.Problem known
            ? known
            : e instanceof MaxUploadSizeExceededException
                ? new Core.Problem(413, "FILE_TOO_LARGE")
                : e instanceof org.springframework.web.ErrorResponse
                        || e
                            instanceof
                            org.springframework.http.converter.HttpMessageNotReadableException
                    ? new Core.Problem(400, "INVALID_INPUT")
                    : new Core.Problem(503, "UNAVAILABLE");
    String trace = Core.id();
    if (p.status >= 500)
      System.err.println(
          trace
              + " "
              + e.getClass().getSimpleName()
              + " "
              + Arrays.stream(e.getStackTrace())
                  .filter(x -> x.getClassName().startsWith("io.docforge"))
                  .findFirst()
                  .orElse(null));
    return ResponseEntity.status(p.status)
        .body(
            Map.of(
                "code", p.code, "message", p.code, "traceId", trace, "retryable", p.status >= 500));
  }
}
