package io.docforge;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class JointEvidenceTest {
  private final LocalDate day = LocalDate.of(2026, 5, 1);

  private JointEvidence.Source cell(String price) {
    return new JointEvidence.Source(
        "广州 住宿 二档 " + price + " 元/人/晚",
        new ObjectMapper()
            .valueToTree(
                Map.of(
                    "kind",
                    "xlsx",
                    "rowLabel",
                    "广州",
                    "headers",
                    List.of("二档"),
                    "value",
                    price,
                    "unit",
                    "元/人/晚")));
  }

  @Test
  void joins() {
    var grade = new JointEvidence.Source("P5～P6 为二档。", null);
    assertTrue(JointEvidence.render("广州 P5", grade, cell("510"), day, day).contains("510"));
    assertThrows(
        Core.Problem.class, () -> JointEvidence.render("广州 P7", grade, cell("510"), day, day));
    assertThrows(
        Core.Problem.class, () -> JointEvidence.render("上海 P5", grade, cell("510"), day, day));
    assertTrue(
        JointEvidence.render("广州二档", cell("460"), cell("510"), day.minusDays(1), day)
            .contains("提高 50 元"));
  }
}
