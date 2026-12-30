package io.docforge;

import static io.docforge.Core.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.*;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.web.bind.annotation.*;

@Profile("m1")
@RestController
@RequestMapping("/api")
class Accounts {
  private final Core c;

  Accounts(Core c) {
    this.c = c;
  }

  @PostMapping("/auth/login")
  Object login(@RequestBody JsonNode body, HttpServletRequest request) {
    String name = required(body, "username");
    String actor = c.space + "-" + name;
    String password = required(body, "password");
    var stored =
        c.scalar(
            "select password_hash from member_account where id=? and binary username=?",
            actor,
            name);
    check(
        stored != null && password.length() <= 72 && c.encoder.matches(password, stored),
        401,
        "UNAUTHENTICATED");
    var user = c.user(actor);
    var session = request.getSession(false);
    if (session != null) session.invalidate();
    request.getSession(true).setAttribute("actor", actor);
    return user.view();
  }

  @PostMapping("/auth/logout")
  void logout(HttpSession session) {
    session.invalidate();
  }

  @GetMapping("/me")
  Object me(HttpSession session) {
    return c.current(session).view();
  }

  @GetMapping("/documents/{doc}/acl")
  Object permissions(@PathVariable String doc, HttpSession session) {
    var user = c.current(session);
    user.admin();
    c.readable(user, doc);
    return Map.of(
        "members",
        c.db.query(
            """
            select m.username,m.member_role,a.actor is not null as allowed
            from member_account m left join document_acl a on a.actor=m.id and a.doc=?
            where m.tenant_id=? order by m.username
            """,
            (rs, i) ->
                Map.of(
                    "memberId", rs.getString(1), "role", rs.getString(2), "read", rs.getBoolean(3)),
            doc,
            user.tenant()));
  }

  @PutMapping("/documents/{doc}/acl/{member}")
  Object access(
      @PathVariable String doc,
      @PathVariable String member,
      @RequestBody JsonNode body,
      HttpSession session) {
    var user = c.current(session);
    user.admin();
    c.readable(user, doc);
    String actor =
        c.scalar(
            "select id from member_account where tenant_id=? and binary username=? and"
                + " member_role='employee'",
            user.tenant(),
            member);
    visible(actor != null);
    valid(body.path("read").isBoolean());
    if (body.get("read").asBoolean())
      c.db.update(
          "insert into document_acl(doc,actor,tenant_id) values(?,?,?) on duplicate key update"
              + " actor=actor",
          doc,
          actor,
          user.tenant());
    else
      c.db.update(
          "delete from document_acl where tenant_id=? and doc=? and actor=?",
          user.tenant(),
          doc,
          actor);
    return Map.of("accepted", true);
  }
}
