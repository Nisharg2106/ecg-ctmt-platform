import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

public class HealthCheck {
    public static void main(String[] args) throws Exception {
        var client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
        var req = HttpRequest.newBuilder(URI.create("http://127.0.0.1:8080/fhir/metadata"))
                .timeout(Duration.ofSeconds(5))
                .GET()
                .build();
        int code = client.send(req, HttpResponse.BodyHandlers.discarding()).statusCode();
        System.exit(code == 200 ? 0 : 1);
    }
}
