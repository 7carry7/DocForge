package io.docforge;

import static io.docforge.Core.*;
import static java.util.Map.of;

import com.fasterxml.jackson.databind.JsonNode;
import io.modelcontextprotocol.server.McpStatelessServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.spec.McpSchema.*;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.*;
import org.springframework.context.annotation.*;

@Configuration(proxyBeanMethods = false)
@Profile("m1")
class Travel {
  private final Core c;
  private final JsonNode fingerprints;

  Travel(Core c) {
    this.c = c;
    fingerprints = c.parse(env("DF_BUSINESS")).path("documents");
  }

  static void seed(Core c) {
    var data = c.parse(env("DF_BUSINESS"));
    c.tx.executeWithoutResult(
        tx -> {
          for (var x : c.parse(env("DF_IDENTITIES"))) {
            var u = c.user(c.space + "-" + required(x, "id"));
            c.db.update(
                "insert into travel_profile values(?,?,?,?) on duplicate key update"
                    + " grade=values(grade),tools=values(tools)",
                u.id(),
                u.tenant(),
                x.path("grade").asText(null),
                required(x, "tools"));
          }
          for (var x : data.path("trips")) {
            var u = c.user(c.space + "-" + required(x, "owner"));
            x.path("nights")
                .fields()
                .forEachRemaining(
                    e ->
                        c.db.update(
                            "insert ignore into travel_night values(?,?,?,?,?,?)",
                            u.tenant(),
                            u.id(),
                            required(x, "id"),
                            required(x, "city"),
                            e.getKey(),
                            e.getValue().asText()));
          }
          for (var x : data.path("claims")) {
            var u = c.user(c.space + "-" + required(x, "owner"));
            c.db.update(
                "insert ignore into travel_claim values(?,?,?,?,?,?)",
                u.tenant(),
                u.id(),
                required(x, "trip"),
                required(x, "id"),
                required(x, "lodging"),
                required(x, "transport"));
          }
          for (var x : data.path("rules"))
            c.db.update(
                "insert ignore into lodging_rule values(?,?,?,?,?,?,?,?,?)",
                c.space + "-" + required(x, "tenant"),
                required(x, "id"),
                required(x, "city"),
                required(x, "tier"),
                required(x, "from"),
                x.path("until").asText(null),
                required(x, "limit"),
                required(x, "policy"),
                required(x, "attachment"));
        });
  }

  @Bean
  List<SyncToolSpecification> travelTools() {
    return List.of(
        tool("get_my_profile", false),
        tool("list_my_trips", false),
        tool("list_my_claims", true),
        tool("estimate_lodging", true));
  }

  private SyncToolSpecification tool(String name, boolean needsTrip) {
    var schema =
        new JsonSchema(
            "object",
            needsTrip ? of("tripId", of("type", "string")) : of(),
            needsTrip ? List.of("tripId") : List.of(),
            false,
            null,
            null);
    return new SyncToolSpecification(
        Tool.builder().name(name).description("本人差旅 / " + name).inputSchema(schema).build(),
        (ctx, req) -> {
          var meta = c.json.valueToTree(req.meta());
          var run = meta.path("runId").asText();
          var actor =
              c.scalar(
                  "select cv.actor from agent_run r join conversation cv on cv.id=r.conversation_id"
                      + " where r.id=? and r.trace=? and r.grant_ref=? and not terminal and"
                      + " deadline>now(6)",
                  run,
                  meta.path("traceId").asText(),
                  meta.path("grantRef").asText());
          if (actor == null) return error("DENIED");
          var call = id();
          try {
            var u = c.user(actor);
            var args = req.arguments();
            visible(args != null && args.keySet().equals(needsTrip ? Set.of("tripId") : Set.of()));
            String trip = needsTrip ? required(c.json.valueToTree(args), "tripId") : "";
            var result =
                c.tx.execute(
                    tx -> {
                      var profile =
                          c.row(
                              "select grade from travel_profile where tenant_id=? and actor=? and"
                                  + " tools='self'",
                              u.tenant(),
                              u.id());
                      var record = execute(u, run, name, trip, profile);
                      var body =
                          c.encode(
                              of("callId", call, "record", record, "at", Instant.now().toString()));
                      c.db.update(
                          "insert into tool_call(id,run_id,tool,status) values(?,?,?,'OK')",
                          call,
                          run,
                          name);
                      c.db.update("insert into tool_result values(?,?)", call, body);
                      return body;
                    });
            return CallToolResult.builder().addTextContent(result).isError(false).build();
          } catch (RuntimeException ex) {
            String reason = ex instanceof Missing ? "NO_RULE" : "DENIED";
            c.db.update(
                "insert into tool_call(id,run_id,tool,status) values(?,?,?,?)",
                call,
                run,
                name,
                reason);
            return error(reason);
          }
        });
  }

  private CallToolResult error(String reason) {
    return CallToolResult.builder().addTextContent(reason).isError(true).build();
  }

  static class Missing extends RuntimeException {}

  private Object execute(
      User u, String run, String name, String trip, Map<String, Object> profile) {
    if (name.equals("get_my_profile")) return profile;
    var nights =
        c.db.queryForList(
            "select trip,city,cast(night as char) as dayOfStay,paid from travel_night where"
                + " tenant_id=? and actor=? order by night",
            u.tenant(),
            u.id());
    if (name.equals("list_my_trips")) return nights;
    nights.removeIf(n -> !trip.equals(n.get("trip")));
    visible(!nights.isEmpty());
    var claims =
        c.db.queryForList(
            "select claim_id,lodging from travel_claim where tenant_id=? and actor=? and trip=?",
            u.tenant(),
            u.id(),
            trip);
    var reimbursed =
        claims.stream()
            .map(x -> (BigDecimal) x.get("lodging"))
            .reduce(BigDecimal.ZERO, BigDecimal::add);
    var result = new LinkedHashMap<String, Object>();
    result.put("trip", trip);
    result.put("claims", claims);
    result.put("reimbursed", reimbursed);
    result.put("nights", nights);
    if (name.equals("list_my_claims")) return result;
    if (!name.equals("estimate_lodging") || !"P6".equals(profile.get("grade"))) throw new Missing();
    var refs = new LinkedHashSet<String>();
    BigDecimal total = BigDecimal.ZERO;
    for (var n : nights) {
      var day = n.get("dayOfStay").toString();
      var rules =
          c.db.queryForList(
              "select * from lodging_rule where tenant_id=? and city=? and tier='二档' and starts<=?"
                  + " and (ends is null or ends>?)",
              u.tenant(),
              n.get("city"),
              day,
              day);
      if (!"上海".equals(n.get("city")) || rules.size() != 1) throw new Missing();
      var r = rules.get(0);
      var cap = (BigDecimal) r.get("cap");
      refs.add(evidence(u, run, day, r.get("policy"), "每晚取实际支出与适用限额的较小值", null));
      refs.add(evidence(u, run, day, r.get("attachment"), "限额!C4", cap));
      refs.add(evidence(u, run, day, "D05", "P6 → 二档", null));
      var allowed = cap.min((BigDecimal) n.get("paid"));
      n.put("cap", cap);
      n.put("allowed", allowed);
      n.put("rule", r.get("rule_id"));
      total = total.add(allowed);
    }
    result.put("refs", refs);
    result.put("remaining", total.subtract(reimbursed).max(BigDecimal.ZERO));
    return result;
  }

  private String evidence(
      User u, String run, String day, Object doc, String match, BigDecimal cap) {
    var rows =
        c.db.queryForList(
            "select e.id,e.excerpt,e.heading,e.source_location,v.fingerprint "
                + Runs.CITATIONS
                + " and r.id=? and v.valid_from<=? and (v.valid_until is null or v.valid_until>?)",
            u.id(),
            u.tenant(),
            run,
            day,
            day);
    String found = null;
    for (var row : rows) {
      boolean trusted = fingerprints.path(doc.toString()).asText().equals(row.get("fingerprint"));
      if (cap == null) {
        if (trusted && row.get("excerpt").toString().contains(match))
          return row.get("id").toString();
      } else {
        var loc = c.parse(row.get("source_location").toString());
        if ("上海".equals(loc.path("rowLabel").asText())
            && loc.path("headers").toString().contains("二档")) {
          if (cap.compareTo(new BigDecimal(loc.path("value").asText())) != 0) throw new Missing();
          if (trusted && match.equals(row.get("heading"))) found = row.get("id").toString();
        }
      }
    }
    if (found == null) throw new Missing();
    return found;
  }
}
