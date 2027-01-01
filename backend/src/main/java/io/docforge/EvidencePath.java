package io.docforge;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.*;
import java.util.regex.Pattern;

/** Rerank only the caller's authorized RRF union before the citation cut-off. */
final class EvidencePath {
  private static final Pattern WORD = Pattern.compile("[\\p{L}\\p{N}_]+");
  private static final Pattern TITLE = Pattern.compile("《([\\p{L}\\p{N}_]{2})》");

  private static Set<String> grams(String text, int n) {
    var result = new HashSet<String>();
    var matcher = WORD.matcher(text);
    while (matcher.find()) {
      for (int i = matcher.start(); i + n <= matcher.end(); i++)
        result.add(text.substring(i, i + n));
    }
    return result;
  }

  private record Row(String source, Set<String> matches, Set<String> bridges) {
    boolean connects(Row other, Set<String> exclude) {
      if (source.isBlank() || other.source.isBlank() || source.equals(other.source)) return false;
      for (String key : bridges)
        if (!exclude.contains(key) && other.bridges.contains(key)) return true;
      return false;
    }
  }

  private static int anchor(List<Row> rows, Map<String, Integer> counts, String query) {
    int best = 0, min = Integer.MAX_VALUE, pos = Integer.MAX_VALUE;
    // Prefer the rarest query bigram, breaking ties by query position then RRF.
    for (int i = 0; i < Math.min(3, rows.size()); i++) {
      for (String word : rows.get(i).matches) {
        int freq = counts.get(word), at = query.indexOf(word);
        if (freq < min || (freq == min && at < pos)) {
          best = i;
          min = freq;
          pos = at;
        }
      }
    }
    return best;
  }

  static List<JsonNode> rank(String question, List<JsonNode> hits) {
    if (hits.size() < 2) return hits;
    String query = question.toLowerCase(Locale.ROOT);
    var words = grams(query, 2);
    if (words.size() < 2) return hits;
    var known = grams(query, 3);
    List<Row> rows = new ArrayList<>();
    Map<String, Integer> counts = new HashMap<>(), frequency = new HashMap<>();
    for (var hit : hits) {
      String text = hit.path("text").asText().toLowerCase(Locale.ROOT);
      var matches = grams(text, 2);
      matches.retainAll(words);
      matches.forEach(w -> counts.merge(w, 1, Integer::sum));
      var links = grams(text, 3);
      links.removeAll(known);
      var titles = TITLE.matcher(text);
      while (titles.find()) if (!words.contains(titles.group(1))) links.add(titles.group());
      links.forEach(w -> frequency.merge(w, 1, Integer::sum));
      rows.add(new Row(hit.path("location").path("source").asText(), matches, links));
    }
    for (var row : rows) row.bridges.removeIf(w -> frequency.get(w) > 3 || frequency.get(w) < 2);
    int start = anchor(rows, counts, query);
    Row root = rows.get(start);
    if (root.matches.size() < 2) return hits;
    for (var row : rows) if (row != root) row.matches.removeAll(root.matches);
    // Maximize distinct additional query terms on a connected set of at most three.
    // Prefer fewer additions, then the smaller sum of original rank positions.
    List<Integer> best = List.of();
    int gain = 0, sum = 0;
    for (int j = 0; j < rows.size(); j++) {
      var mid = rows.get(j);
      if (!root.connects(mid, Set.of())) continue;
      int extra = mid.matches.size();
      if (extra > gain || (extra == gain && extra > 0 && best.size() > 1)) {
        best = List.of(j);
        gain = extra;
        sum = j;
      }
      for (int k = 0; k < rows.size(); k++) {
        if (k == start || k == j) continue;
        var end = rows.get(k);
        int added = 0;
        for (var word : end.matches) if (!mid.matches.contains(word)) added++;
        if (added == 0 || extra + added < gain) continue;
        if (!(mid.connects(end, root.bridges) || (extra > 0 && root.connects(end, Set.of()))))
          continue;
        if (extra + added > gain || (best.size() == 2 && j + k < sum)) {
          best = List.of(j, k);
          gain = extra + added;
          sum = j + k;
        }
      }
    }
    if (best.isEmpty()) return hits;
    var order = new LinkedHashSet<Integer>();
    order.add(0);
    order.add(start);
    order.addAll(best);
    for (int i = 0; i < hits.size(); i++) order.add(i);
    return order.stream().map(hits::get).toList();
  }
}
