package io.docforge;

import static io.docforge.Core.*;

import com.fasterxml.jackson.databind.JsonNode;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.regex.Pattern;

/** Compute only from the two authorized database rows, never model-supplied amounts. */
final class JointEvidence {
  record Source(String excerpt, JsonNode location) {}

  private record Rate(String city, String tier, BigDecimal amount) {}

  private static Rate rate(Source source, String question) {
    var loc = source.location();
    var city = required(loc, "rowLabel");
    var headers = loc.path("headers");
    valid(
        "xlsx".equals(required(loc, "kind"))
            && "元/人/晚".equals(required(loc, "unit"))
            && headers.isArray()
            && !headers.isEmpty()
            && question.contains(city));
    var tier = headers.get(headers.size() - 1).asText();
    var value = required(loc, "value");
    valid(
        tier.matches("[一二三四五六七八九十]档")
            && value.matches("[0-9]{1,8}(\\.[0-9]{1,2})?")
            && source.excerpt().contains(city)
            && source.excerpt().contains(tier)
            && source.excerpt().contains(value));
    return new Rate(city, tier, new BigDecimal(value));
  }

  static String render(String question, Source first, Source second, LocalDate a, LocalDate b) {
    Rate last = rate(second, question);
    if (a.equals(b)) {
      var grade = Pattern.compile("(?i)P([0-9]{1,3})(?![0-9])").matcher(question);
      valid(grade.find());
      int n = Integer.parseInt(grade.group(1));
      var range =
          Pattern.compile("P(\\d+)[～~至-]P(\\d+)\\s*为([一二三四五六七八九十]档)").matcher(first.excerpt());
      valid(
          range.find()
              && Integer.parseInt(range.group(1)) <= n
              && n <= Integer.parseInt(range.group(2))
              && range.group(3).equals(last.tier())
              && !grade.find());
      return "P"
          + n
          + " 对应"
          + last.tier()
          + "，"
          + last.city()
          + "住宿限额为 "
          + last.amount()
          + " 元/人/晚。";
    }
    Rate old = rate(first, question);
    valid(
        a.isBefore(b)
            && old.city().equals(last.city())
            && old.tier().equals(last.tier())
            && question.contains(old.tier()));
    var delta = last.amount().subtract(old.amount());
    String change =
        delta.signum() == 0 ? "不变" : (delta.signum() > 0 ? "提高 " : "降低 ") + delta.abs() + " 元";
    return last.city()
        + last.tier()
        + "住宿限额（每人每晚）"
        + a
        + " 为 "
        + old.amount()
        + " 元，"
        + b
        + " 为 "
        + last.amount()
        + " 元，"
        + change
        + "。";
  }
}
