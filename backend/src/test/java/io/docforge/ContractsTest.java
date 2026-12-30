package io.docforge;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.SpecificationVersion;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;

class ContractsTest {
  @Test
  void sharedCases() throws Exception {
    var root = Path.of("../contracts");
    var factory = SchemaRegistry.withDefaultDialect(SpecificationVersion.DRAFT_2020_12);
    var mapper = new ObjectMapper();
    var cases = Files.readAllLines(root.resolve("examples.jsonl"));
    assertFalse(cases.isEmpty());
    for (var line : cases) {
      var sample = mapper.readTree(line);
      var file = root.resolve("events/" + sample.get("key").asText() + ".schema.json");
      var schema = factory.getSchema(mapper.readTree(file.toFile()));
      assertEquals(
          sample.get("valid").asBoolean(), schema.validate(sample.get("payload")).isEmpty(), line);
    }
  }
}
