package io.docforge;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

class CitationTest {
  @Test
  void unknownAndUnsupportedCitationsAreRejected() {
    assertThrows(Core.Problem.class, () -> Runs.verifyCitation(null, "500", false));
    assertThrows(Core.Problem.class, () -> Runs.verifyCitation("450", "500", false));
    assertThrows(Core.Problem.class, () -> Runs.verifyCitation("450", "500", true));
    assertDoesNotThrow(() -> Runs.verifyCitation("每晚 450 元", "450 元", false));
  }
}
