package io.docforge;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;

class EvidencePathTest {
  private final ObjectMapper mapper = new ObjectMapper();

  private JsonNode hit(String source, String text) {
    var row = mapper.createObjectNode().put("text", text);
    row.putObject("location").put("source", source);
    return row;
  }

  @Test
  void promotesIntermediateAndTargetBeforeTruncation() {
    List<JsonNode> rows = new ArrayList<>();
    var root = hit("a", "远海展览由蓝鲸社主办。");
    var middle = hit("b", "蓝鲸社使用小松馆。");
    var target = hit("c", "小松馆的开放时间为上午。");
    rows.add(root);
    for (int i = 0; i < 12; i++) rows.add(hit("other", "普通展览开放时间" + i));
    rows.add(target);
    rows.add(middle);
    var ranked = EvidencePath.rank("远海展览场馆的开放时间？", rows);
    assertEquals(List.of(root, middle, target), ranked.subList(0, 3));
    assertEquals(rows.size(), ranked.size());
    assertEquals(rows.subList(1, 13), ranked.subList(3, 15));
  }

  @Test
  void preservesOriginalWhenNoCrossSourceOrNoNewQueryTerm() {
    var rows =
        List.of(
            hit("a", "远海展览由蓝鲸社承办。"),
            hit("b", "其他资料。"),
            hit("a", "蓝鲸社的地址是北区。"),
            hit("c", "蓝鲸社拥有三个部门。"));
    assertEquals(rows, EvidencePath.rank("远海展览承办方地址", rows));
    assertEquals(rows, EvidencePath.rank("远海展览", rows));
    assertEquals(rows, EvidencePath.rank("", rows));
  }

  @Test
  void keepsFirstAndBothConflictingPassages() {
    var rows = List.of(hit("a", "雪山队的队长是林子云。"), hit("b", "雪山队的队长是谢朝生。"), hit("c", "林子云的电话为123。"));
    var ranked = EvidencePath.rank("雪山队队长的电话", rows);
    assertEquals(rows.get(0), ranked.get(0));
    assertEquals(new HashSet<>(rows), new HashSet<>(ranked));
  }
}
