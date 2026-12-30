package io.docforge;

import static io.docforge.Core.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import java.util.concurrent.*;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.*;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;

class AccessIT {
  private Core c;
  private MockMvc mvc;

  @BeforeEach
  void setup() {
    assertTrue(env("DF_SPACE").matches("acl[0-9a-f]{16}"));
    var ds =
        new DriverManagerDataSource(
            "jdbc:mysql://127.0.0.1:13306/docforge_test?allowPublicKeyRetrieval=true&sslMode=DISABLED",
            "docforge",
            env("DF_PASSWORD"));
    Flyway.configure()
        .dataSource(ds)
        .baselineOnMigrate(true)
        .baselineVersion("0")
        .table("docforge_schema_history")
        .load()
        .migrate();
    c =
        new Core(
            new JdbcTemplate(ds),
            new TransactionTemplate(new DataSourceTransactionManager(ds)),
            new ObjectMapper());
    c.run(null);
    mvc =
        MockMvcBuilders.standaloneSetup(new Accounts(c), new Documents(c))
            .setControllerAdvice(new Errors())
            .build();
  }

  @AfterEach
  void cleanup() {
    if (c == null) return;
    for (String table : List.of("document_acl", "document", "knowledge_base", "member_account"))
      c.db.update(
          "delete from " + table + " where tenant_id in (?,?)", c.space + "-A", c.space + "-B");
    c.db.update("delete from tenant where id in (?,?)", c.space + "-A", c.space + "-B");
  }

  MockHttpSession login(String name) throws Exception {
    var identity = c.parse(env("DF_IDENTITIES"));
    var account =
        identity.findParents("id").stream()
            .filter(u -> u.get("id").asText().equals(name))
            .findFirst()
            .orElseThrow();
    var body =
        Map.of(
            "username",
            name,
            "password",
            required(c.parse(env("DF_ACCOUNTS")), name),
            "role",
            "admin",
            "tenantId",
            "B");
    var result =
        mvc.perform(post("/api/auth/login").contentType("application/json").content(c.encode(body)))
            .andExpect(status().isOk())
            .andReturn();
    var session = (MockHttpSession) result.getRequest().getSession(false);
    mvc.perform(get("/api/me").session(session))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.memberId").value(name))
        .andExpect(jsonPath("$.role").value(required(account, "role")))
        .andExpect(jsonPath("$.tenantId").value(required(account, "tenant")));
    return session;
  }

  String mockDoc(User user, String kb, String title, String audience) {
    String doc = id();
    c.db.update(
        "insert into document(id,tenant_id,kb,title,target) values(?,?,?,?,?)",
        doc,
        user.tenant(),
        kb,
        title,
        id());
    c.initializeAcl(user, doc, user.audienceGroup(audience));
    return doc;
  }

  void denied(User user, String doc) {
    assertEquals(404, assertThrows(Problem.class, () -> c.readable(user, doc)).status);
  }

  @Test
  void b01() throws Exception {
    mvc.perform(get("/api/me")).andExpect(status().isUnauthorized());
    mvc.perform(
            post("/api/auth/login")
                .contentType("application/json")
                .content(c.encode(Map.of("username", "A-admin", "password", "invalid"))))
        .andExpect(status().isUnauthorized());
    var admin = login("A-admin");
    var employee = login("A-001");
    var restricted = login("A-002");
    var other = login("B-admin");
    var b = login("B-001");
    var u = c.current(admin);
    for (var session : List.of(employee, restricted, b))
      mvc.perform(
              multipart("/api/documents")
                  .file("file", new byte[] {1})
                  .header("Idempotency-Key", id())
                  .session(session))
          .andExpect(status().isForbidden());
    assertNull(c.scalar("select id from knowledge_base where tenant_id=?", u.tenant()));
    Set<String> keys = new HashSet<>();
    var pool = Executors.newFixedThreadPool(6);
    try {
      var barrier = new CyclicBarrier(6);
      List<Callable<String>> tasks =
          Collections.nCopies(
              6,
              () -> {
                barrier.await(10, TimeUnit.SECONDS);
                return c.tx.execute(s -> c.defaultKnowledgeBase(u));
              });
      for (var f : pool.invokeAll(tasks)) keys.add(f.get());
    } finally {
      pool.shutdownNow();
    }
    assertEquals(1, keys.size());
    String kb = keys.iterator().next();
    String kbB = c.tx.execute(s -> c.defaultKnowledgeBase(c.current(other)));
    assertNotEquals(kb, kbB);
    String d01 = mockDoc(u, kb, "D01", "standard"), d09 = mockDoc(u, kb, "D09", "all");
    String d10 = mockDoc(c.current(other), kbB, "D10", "standard");
    c.readable(c.current(b), d10);
    c.readable(c.current(employee), d01);
    c.readable(c.current(restricted), d09);
    denied(c.current(restricted), d01);
    denied(c.current(other), d09);
    denied(u, d10);
    assertThrows(DataIntegrityViolationException.class, () -> mockDoc(u, kbB, "invalid", "all"));
    assertThrows(
        DataIntegrityViolationException.class,
        () ->
            c.db.update(
                "insert into document_acl(doc,actor,tenant_id) values(?,?,?)",
                d01,
                c.current(b).id(),
                u.tenant()));
    String acl = "/api/documents/" + d01 + "/acl";
    mvc.perform(get(acl).session(admin))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.members.length()").value(3))
        .andExpect(jsonPath("$.members[1].memberId").value("A-002"))
        .andExpect(jsonPath("$.members[1].read").value(false));
    mvc.perform(get(acl).session(employee)).andExpect(status().isForbidden());
    mvc.perform(get(acl).session(other)).andExpect(status().isNotFound());
    for (String name : List.of("B-001", "A-admin", "unknown"))
      mvc.perform(
              put(acl + "/" + name)
                  .session(admin)
                  .contentType("application/json")
                  .content("{\"read\":true}"))
          .andExpect(status().isNotFound());
    mvc.perform(
            put(acl + "/A-002")
                .session(employee)
                .contentType("application/json")
                .content("{\"read\":true}"))
        .andExpect(status().isForbidden());
    mvc.perform(put(acl + "/A-002").session(admin).contentType("application/json").content("{}"))
        .andExpect(status().isBadRequest());
    for (boolean allow : List.of(true, true, false, false)) {
      mvc.perform(
              put(acl + "/A-002")
                  .session(admin)
                  .contentType("application/json")
                  .content(c.encode(Map.of("read", allow))))
          .andExpect(status().isOk());
      if (allow) c.readable(c.current(restricted), d01);
      else denied(c.current(restricted), d01);
      c.readable(c.current(restricted), d09);
    }
    mvc.perform(post("/api/auth/logout").session(admin)).andExpect(status().isOk());
    assertTrue(admin.isInvalid());
  }
}
