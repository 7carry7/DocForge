package io.docforge;

import static io.docforge.Core.*;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.*;

final class EvidenceChain {
  record Source(String document, String text) {}

  static String render(String mode, List<Source> sources, JsonNode links) {
    valid(Set.of("parallel", "chain").contains(mode) && sources.size() >= 2 && sources.size() <= 3);
    valid(links.isArray() && links.size() == (mode.equals("chain") ? sources.size() - 1 : 0));
    valid(sources.stream().map(Source::document).distinct().count() >= 2);
    valid(sources.stream().map(Source::text).distinct().count() == sources.size());
    for (int i = 0; i < links.size(); i++) {
      String key = links.get(i).asText("");
      valid(
          links.get(i).isTextual()
              && key.strip().length() >= 2
              && key.length() <= 60
              && sources.get(i).text().contains(key)
              && sources.get(i + 1).text().contains(key));
    }
    // No model-generated factual text reaches the answer.
    var parts = new ArrayList<String>();
    for (int i = 0; i < sources.size(); i++) {
      String quote = sources.get(i).text();
      valid(!quote.isBlank() && quote.length() <= 400);
      parts.add("[" + (i + 1) + "] " + quote);
    }
    return String.join(mode.equals("chain") ? " → " : "\n", parts);
  }
}
