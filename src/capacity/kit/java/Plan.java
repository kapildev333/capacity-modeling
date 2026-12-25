import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/** Java 17+ transport bridge. The application owns JSON parsing and validation. */
public final class Plan {
    private static final int MAX_INPUT = 32 * 1024;
    private static final HttpClient CLIENT = HttpClient.newBuilder()
        .version(HttpClient.Version.HTTP_1_1)
        .proxy(HttpClient.Builder.NO_PROXY)
        .followRedirects(HttpClient.Redirect.NEVER)
        .connectTimeout(Duration.ofSeconds(3))
        .build();

    // Bound the payload as it arrives, including chunked responses without Content-Length.
    private static final class Body implements HttpResponse.BodySubscriber<byte[]> {
        private final HttpResponse.BodySubscriber<byte[]> sink = HttpResponse.BodySubscribers.ofByteArray();
        private Flow.Subscription stream;
        private int remaining = 128 * 1024;

        public CompletionStage<byte[]> getBody() { return sink.getBody(); }
        public void onSubscribe(Flow.Subscription s) { stream = s; sink.onSubscribe(s); }
        public void onError(Throwable t) { sink.onError(t); }
        public void onComplete() { sink.onComplete(); }
        public void onNext(List<ByteBuffer> buffers) {
            for (ByteBuffer b : buffers) {
                remaining -= b.remaining();
                if (remaining < 0) {
                    stream.cancel();
                    sink.onError(new IOException("Response exceeds 128 KiB"));
                    return;
                }
            }
            sink.onNext(buffers);
        }
    }

    public static byte[] submit(String origin, String key, byte[] scenario)
            throws IOException, InterruptedException {
        URI base;
        try { base = URI.create(origin == null ? "" : origin); }
        catch (IllegalArgumentException e) { throw new IOException("Invalid CAPACITY_URL"); }
        boolean local = "http".equals(base.getScheme()) && "127.0.0.1".equals(base.getHost());
        if (base.getHost() == null || (!local && !"https".equals(base.getScheme()))
                || base.getPort() > 65535 || base.getPort() == 0 || base.getUserInfo() != null
                || base.getRawQuery() != null || base.getRawFragment() != null
                || !base.getRawPath().matches("/?")) {
            throw new IOException("Use an HTTPS origin or http://127.0.0.1 with an optional port");
        }
        if (key == null || !key.matches("[!-~]{32,4096}") || key.chars().distinct().count() < 8)
            throw new IOException("Invalid CAPACITY_API_KEY");
        if (scenario.length > MAX_INPUT) throw new IOException("Scenario exceeds 32 KiB");

        var request = HttpRequest.newBuilder(base.resolve("/v1/plans"))
            .header("Authorization", "Bearer " + key)
            .header("Content-Type", "application/json")
            .header("Accept", "application/json")
            .timeout(Duration.ofSeconds(10))
            .POST(HttpRequest.BodyPublishers.ofByteArray(scenario)).build();
        var pending = CLIENT.sendAsync(request, ignored -> new Body());
        HttpResponse<byte[]> response;
        try {
            response = pending.get(10, TimeUnit.SECONDS);
        } catch (ExecutionException | TimeoutException e) {
            throw new IOException("Planner request failed, timed out or exceeded response limit");
        } finally {
            if (!pending.isDone()) pending.cancel(true);
        }
        if (response.statusCode() != 200)
            throw new IOException("Planner returned HTTP " + response.statusCode());
        String type = response.headers().firstValue("Content-Type").orElse("").split(";", 2)[0];
        if (!type.trim().equalsIgnoreCase("application/json") || response.body().length == 0
                || !response.headers().firstValue("Content-Encoding").orElse("identity").equalsIgnoreCase("identity"))
            throw new IOException("Expected uncompressed JSON from planner");
        return response.body();
    }

    public static void main(String[] args) {
        try {
            byte[] input = System.in.readNBytes(MAX_INPUT + 1);
            byte[] output = submit(System.getenv("CAPACITY_URL"), System.getenv("CAPACITY_API_KEY"), input);
            System.out.write(output, 0, output.length);
            if (System.out.checkError()) throw new IOException("Cannot write plan");
        } catch (IOException e) {
            System.err.println(e.getMessage());
            System.exit(1);
        } catch (InterruptedException | RuntimeException e) {
            System.err.println("Planner request failed");
            System.exit(1);
        }
    }
}
