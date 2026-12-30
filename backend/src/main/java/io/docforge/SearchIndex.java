package io.docforge;

import static io.docforge.Core.*;
import static java.util.Map.of;

import com.fasterxml.jackson.databind.JsonNode;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Component;

@Component
@Profile("m1")
class SearchIndex {
  private final Core c;
  private final HttpClient http = HttpClient.newHttpClient();
  private final String url;

  SearchIndex(Core c) {
    this.c = c;
    url = "http://127.0.0.1:19200/" + c.bucket;
  }

  private JsonNode call(String method, String path, String body) throws Exception {
    var req =
        HttpRequest.newBuilder(URI.create(url + path))
            .timeout(Duration.ofSeconds(6))
            .header(
                "Content-Type", path.contains("bulk") ? "application/x-ndjson" : "application/json")
            .method(method, HttpRequest.BodyPublishers.ofString(body))
            .build();
    var res = http.send(req, HttpResponse.BodyHandlers.ofString());
    if (method.equals("HEAD") && res.statusCode() == 404) return null;
    check(res.statusCode() / 100 == 2, 503, "INDEX_UNAVAILABLE");
    return method.equals("HEAD") ? c.json.createObjectNode() : c.parse(res.body());
  }

  private synchronized void ensureIndex() throws Exception {
    if (call("HEAD", "", "") == null) {
      var props = new HashMap<String, Object>();
      for (String field : List.of("tenant", "version", "attempt", "chunkId"))
        props.put(field, of("type", "keyword"));
      props.put("text", of("type", "text", "analyzer", "standard", "similarity", "BM25"));
      props.put("location", of("type", "object", "enabled", false));
      call(
          "PUT",
          "",
          c.encode(
              of(
                  "settings",
                  of("number_of_replicas", 0),
                  "mappings",
                  of("dynamic", "strict", "properties", props))));
    }
  }

  void write(String tenant, String version, String attempt, JsonNode chunks) throws Exception {
    ensureIndex();
    var lines = new StringBuilder();
    for (var chunk : chunks) {
      var doc = chunk.deepCopy();
      var item = (com.fasterxml.jackson.databind.node.ObjectNode) doc;
      item.put("tenant", tenant).put("version", version).put("attempt", attempt);
      lines
          .append(c.encode(of("index", of("_id", attempt + "-" + required(chunk, "chunkId")))))
          .append('\n');
      lines.append(c.encode(item)).append('\n');
    }
    var result = call("POST", "/_bulk?refresh=wait_for", lines.toString());
    check(
        !result.path("errors").asBoolean(true) && result.path("items").size() == chunks.size(),
        503,
        "INDEX_WRITE");
  }

  void verify(String attempt, List<String> ids) throws Exception {
    var term = of("term", of("attempt", attempt));
    var count = call("POST", "/_count", c.encode(of("query", term)));
    check(count.path("count").asInt() == ids.size(), 409, "INCOMPLETE_BATCH");
    for (int i = 0; i < ids.size(); i += 100) {
      var expected = ids.subList(i, Math.min(i + 100, ids.size()));
      var filters =
          List.of(term, of("terms", of("chunkId", expected)), of("exists", of("field", "text")));
      var result =
          call("POST", "/_count", c.encode(of("query", of("bool", of("filter", filters)))));
      check(result.path("count").asInt() == expected.size(), 409, "INCOMPLETE_BATCH");
    }
  }

  List<JsonNode> search(User user, String query) throws Exception {
    var attempts =
        c.db.queryForList(
            """
            select v.published_attempt from document d join document_acl a on a.doc=d.id
            join document_version v on v.id=d.published where d.tenant_id=? and a.actor=?
            """,
            String.class,
            user.tenant(),
            user.id());
    if (attempts.isEmpty()) return List.of();
    var filters =
        List.of(of("term", of("tenant", user.tenant())), of("terms", of("attempt", attempts)));
    var match = of("match", of("text", of("query", query, "minimum_should_match", "25%")));
    var q = of("bool", of("filter", filters, "must", match));
    var result = call("POST", "/_search", c.encode(of("size", 5, "query", q)));
    check(
        !result.path("timed_out").asBoolean() && result.path("_shards").path("failed").asInt() == 0,
        503,
        "INDEX_UNAVAILABLE");
    var list = new ArrayList<JsonNode>();
    for (var hit : result.path("hits").path("hits")) list.add(hit.path("_source"));
    return list;
  }
}
