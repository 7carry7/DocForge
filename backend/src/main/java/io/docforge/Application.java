package io.docforge;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@SpringBootApplication
@RestController
public class Application {
  private final HttpClient client = HttpClient.newHttpClient();
  private final ObjectMapper mapper = new ObjectMapper();

  public static void main(String[] args) {
    SpringApplication.run(Application.class, args);
  }

  record Health(String status, String python) {}

  @GetMapping("/api/health")
  ResponseEntity<Health> health() {
    var request =
        HttpRequest.newBuilder(URI.create("http://127.0.0.1:8000/health"))
            .timeout(Duration.ofSeconds(2))
            .build();
    try {
      var response = client.send(request, HttpResponse.BodyHandlers.ofString());
      if (response.statusCode() == 200
          && "UP".equals(mapper.readTree(response.body()).path("status").asText())) {
        return ResponseEntity.ok(new Health("UP", "UP"));
      }
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    } catch (java.io.IOException e) {
      // Downstream unavailable or malformed response.
    }
    return ResponseEntity.status(503).body(new Health("DEGRADED", "DOWN"));
  }
}
