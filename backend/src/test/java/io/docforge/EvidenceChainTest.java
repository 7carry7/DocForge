package io.docforge;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.Test;

class EvidenceChainTest {
  @Test
  void verifiesRelationships() {
    var a = new EvidenceChain.Source("a", "丙项目移交蓝组。");
    var b = new EvidenceChain.Source("b", "蓝组驻地为北区。");
    var links = new ObjectMapper().createArrayNode().add("蓝组");
    assertTrue(EvidenceChain.render("chain", List.of(a, b), links).contains("北区"));
    assertThrows(
        Core.Problem.class,
        () -> EvidenceChain.render("chain", List.of(a, b), links.deepCopy().removeAll().add("红组")));
    assertThrows(Core.Problem.class, () -> EvidenceChain.render("parallel", List.of(a, b), links));
    assertThrows(
        Core.Problem.class,
        () ->
            EvidenceChain.render(
                "chain", List.of(a, new EvidenceChain.Source("a", b.text())), links));
    assertThrows(Core.Problem.class, () -> EvidenceChain.render("chain", List.of(a, a), links));
  }
}
