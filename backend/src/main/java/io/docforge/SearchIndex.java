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

  private boolean ready;

  private synchronized void ensureIndex() throws Exception {
    if (ready) return;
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
    call(
        "PUT",
        "/_mapping",
        c.encode(
            of(
                "properties",
                of(
                    "vector",
                    of("type", "dense_vector", "dims", 1024, "index", true, "similarity", "cosine"),
                    "grades",
                    of("type", "keyword"),
                    "model",
                    of("type", "keyword")))));
    ready = true;
  }

  private float[] decode(String encoded) {
    valid(encoded.length() == 5464);
    byte[] bytes;
    try {
      bytes = Base64.getDecoder().decode(encoded);
    } catch (IllegalArgumentException e) {
      throw new Problem(400, "INVALID_INPUT");
    }
    valid(bytes.length == 4096);
    float[] values = new float[1024];
    java.nio.ByteBuffer.wrap(bytes).asFloatBuffer().get(values);
    for (float value : values) valid(Float.isFinite(value));
    return values;
  }

  void write(String tenant, String version, String attempt, JsonNode chunks) throws Exception {
    ensureIndex();
    var lines = new StringBuilder();
    for (var chunk : chunks) {
      var doc = chunk.deepCopy();
      var item = (com.fasterxml.jackson.databind.node.ObjectNode) doc;
      var range =
          java.util.regex.Pattern.compile("P(\\d{1,3})[～~至-]P(\\d{1,3})\\s*为[一二三四五六七八九十]+档")
              .matcher(required(item, "text"));
      if (range.find()) {
        var grades = item.putArray("grades");
        for (int g = Integer.parseInt(range.group(1)); g <= Integer.parseInt(range.group(2)); g++)
          grades.add("P" + g);
      }
      if (item.has("embedding")) {
        valid("Xenova/bge-m3@4de13258:int8".equals(required(item, "model")));
        item.set("vector", c.json.valueToTree(decode(item.remove("embedding").asText())));
      }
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

  List<JsonNode> missing(User user, String doc, JsonNode updates) throws Exception {
    user.admin();
    c.readable(user, doc);
    String attempt =
        c.scalar(
            "select v.published_attempt from document d join document_version v on "
                + "v.id=d.published where d.tenant_id=? and d.id=?",
            user.tenant(),
            doc);
    visible(attempt != null);
    ensureIndex();
    if (updates != null) {
      valid(updates.isArray() && updates.size() > 0 && updates.size() <= 8);
      StringBuilder lines = new StringBuilder();
      for (var entry : updates) {
        String id = required(entry, "chunkId");
        valid(id.matches("[a-f0-9]{64}"));
        check(attempt.equals(required(entry, "attempt")), 409, "STALE_ATTEMPT");
        lines.append(c.encode(of("update", of("_id", attempt + "-" + id)))).append('\n');
        lines
            .append(
                c.encode(
                    of(
                        "doc",
                        of(
                            "vector",
                            decode(required(entry, "embedding")),
                            "model",
                            "Xenova/bge-m3@4de13258:int8"))))
            .append('\n');
      }
      check(
          !call("POST", "/_bulk?refresh=wait_for", lines.toString()).path("errors").asBoolean(true),
          409,
          "INDEX_WRITE");
    }
    return hits(
        of(
            "size",
            8,
            "_source",
            List.of("attempt", "chunkId", "text"),
            "query",
            of(
                "bool",
                of(
                    "filter",
                    of("term", of("attempt", attempt)),
                    "must_not",
                    of("exists", of("field", "vector"))))));
  }

  private List<JsonNode> hits(Object query) throws Exception {
    var result = call("POST", "/_search", c.encode(query));
    check(
        !result.path("timed_out").asBoolean() && result.path("_shards").path("failed").asInt() == 0,
        503,
        "INDEX_UNAVAILABLE");
    var list = new ArrayList<JsonNode>();
    for (var hit : result.path("hits").path("hits")) list.add(hit.path("_source"));
    return list;
  }

  List<JsonNode> search(User user, String query, String embedding, java.time.LocalDate date)
      throws Exception {
    var attempts =
        c.db.queryForList(
            """
select v.published_attempt from document d join document_acl a on a.doc=d.id
join document_version v on v.id=d.published where d.tenant_id=? and a.actor=?
and (v.valid_from is null or v.valid_from<=?) and (v.valid_until is null or v.valid_until>?)
""",
            String.class,
            user.tenant(),
            user.id(),
            date,
            date);
    if (attempts.isEmpty()) return List.of();
    var filters =
        List.of(of("term", of("tenant", user.tenant())), of("terms", of("attempt", attempts)));
    Object match = of("match", of("text", of("query", query, "minimum_should_match", "25%")));
    var grade = java.util.regex.Pattern.compile("(?i)P[0-9]{1,3}(?![0-9])").matcher(query);
    if (grade.find())
      match =
          of(
              "bool",
              of(
                  "should",
                  List.of(
                      match,
                      of(
                          "term",
                          of(
                              "grades",
                              of("value", grade.group().toUpperCase(Locale.ROOT), "boost", 20)))),
                  "minimum_should_match",
                  1));
    var source = of("excludes", List.of("vector"));
    var dense =
        java.util.concurrent.CompletableFuture.supplyAsync(
            () -> {
              if (embedding.isBlank()) return List.<JsonNode>of();
              try {
                return hits(
                    of(
                        "size",
                        20,
                        "_source",
                        source,
                        "knn",
                        of(
                            "field",
                            "vector",
                            "k",
                            20,
                            "num_candidates",
                            100,
                            "query_vector",
                            decode(embedding),
                            "filter",
                            filters)));
              } catch (Exception e) {
                return List.<JsonNode>of();
              }
            });
    var sparse =
        hits(
            of(
                "size",
                20,
                "_source",
                source,
                "query",
                of("bool", of("filter", filters, "must", match))));
    var unique = new LinkedHashMap<String, JsonNode>();
    var scores = new HashMap<String, Double>();
    for (var route : List.of(sparse, dense.join())) {
      int rank = 0;
      for (var hit : route) {
        String id = required(hit, "chunkId");
        var item =
            (com.fasterxml.jackson.databind.node.ObjectNode) unique.computeIfAbsent(id, k -> hit);
        item.put(route == sparse ? "bm25Rank" : "vectorRank", ++rank);
        scores.merge(id, 1.0 / (60 + rank), Double::sum);
      }
    }
    return unique.values().stream()
        .sorted(Comparator.comparingDouble((JsonNode x) -> -scores.get(required(x, "chunkId"))))
        .toList();
  }
}
