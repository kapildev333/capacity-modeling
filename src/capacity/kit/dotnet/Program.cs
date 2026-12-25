using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;
using System.Text.RegularExpressions;

static int Fail(string message)
{
    Console.Error.WriteLine(message);
    return 1;
}

static async Task<byte[]> ReadBounded(Stream source, int limit, CancellationToken token)
{
    byte[] buffer = new byte[limit + 1];
    int count = await source.ReadAtLeastAsync(buffer, buffer.Length, false, token);
    if (count > limit) throw new InvalidDataException();
    return buffer[..count];
}

static bool Strings(JsonElement array) =>
    array.ValueKind == JsonValueKind.Array &&
    array.EnumerateArray().All(v => v.ValueKind == JsonValueKind.String);

static bool Amount(JsonElement value) =>
    value.ValueKind == JsonValueKind.Number && value.TryGetDouble(out double n) &&
    double.IsFinite(n) && n >= 0;

static bool OptionalAmount(JsonElement value) =>
    value.ValueKind == JsonValueKind.Null || Amount(value);

static bool Details(JsonElement details, string model)
{
    if (details.ValueKind != JsonValueKind.Object) return false;
    if (model == "worker.v1")
        return Amount(details.GetProperty("required_jobs_s")) &&
               Amount(details.GetProperty("capacity_jobs_s")) &&
               Amount(details.GetProperty("drain_seconds"));

    return Amount(details.GetProperty("effective_rps")) &&
           Amount(details.GetProperty("usable_rps_per_pod")) &&
           Amount(details.GetProperty("surviving_capacity_rps")) &&
           Amount(details.GetProperty("db_required_qps")) &&
           details.GetProperty("pods_per_zone").GetInt64() >= 0 &&
           details.GetProperty("surviving_pods").GetInt64() >= 0 &&
           details.GetProperty("peak_only_pods").GetInt64() >= 0 &&
           details.GetProperty("reserve_pods").GetInt64() >= 0 &&
           OptionalAmount(details.GetProperty("reserve_cost_usd"));
}

static bool Constraint(JsonElement item)
{
    if (item.ValueKind != JsonValueKind.Object ||
        string.IsNullOrWhiteSpace(item.GetProperty("name").GetString()) ||
        !Amount(item.GetProperty("required"))) return false;

    var available = item.GetProperty("available");
    return item.GetProperty("state").GetString() switch
    {
        "unknown" => available.ValueKind == JsonValueKind.Null,
        "pass" or "fail" => Amount(available),
        _ => false
    };
}

static bool Matches(JsonElement plan, string model) =>
    plan.GetProperty("schema").GetString() == "1.0" &&
    plan.GetProperty("model").GetString() == model &&
    plan.GetProperty("unit").GetString() == (model == "http.v1" ? "pod" : "worker") &&
    plan.GetProperty("total_units").GetInt64() >= 0 &&
    plan.GetProperty("status").GetString() is "illustrative" or "feasible" or "infeasible" or "unverified" &&
    Details(plan.GetProperty("details"), model) &&
    plan.GetProperty("constraints").GetArrayLength() > 0 &&
    plan.GetProperty("constraints").EnumerateArray().All(Constraint) &&
    OptionalAmount(plan.GetProperty("cost_usd")) &&
    plan.GetProperty("evidence").ValueKind is JsonValueKind.String or JsonValueKind.Null &&
    (plan.GetProperty("evaluated_on").GetString() is not string date ||
        DateOnly.TryParseExact(date, "yyyy-MM-dd", out _)) &&
    Strings(plan.GetProperty("trace")) && Strings(plan.GetProperty("warnings"));

string origin = Environment.GetEnvironmentVariable("CAPACITY_URL") ?? "http://127.0.0.1:8000";
string? key = Environment.GetEnvironmentVariable("CAPACITY_API_KEY");
const string pattern = @"\A(?:https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])|http://127\.0\.0\.1)(?::[1-9][0-9]{0,4})?/?\z";
if (!Regex.IsMatch(origin, pattern) || !Uri.TryCreate(origin, UriKind.Absolute, out Uri? server))
    return Fail("Use an HTTPS origin or http://127.0.0.1 with an optional port.");
if (key is null || key.Length < 32 || key.Any(c => c < '!' || c > '~') || key.Distinct().Count() < 8)
    return Fail("Set CAPACITY_API_KEY to the service's printable ASCII key.");

string stage = "Expected a v1 JSON scenario of at most 32 KiB.";
try
{
    byte[] body = await ReadBounded(Console.OpenStandardInput(), 32 * 1024, CancellationToken.None);
    using var scenario = JsonDocument.Parse(body);
    string? model = scenario.RootElement.GetProperty("model").GetString();
    if (model is not ("http.v1" or "worker.v1") ||
        scenario.RootElement.GetProperty("schema").GetString() != "1.0")
        return Fail(stage);

    stage = "Cannot reach the planner.";
    using var client = new HttpClient(new HttpClientHandler {
        AllowAutoRedirect = false, UseProxy = false, UseCookies = false
    });
    using var request = new HttpRequestMessage(HttpMethod.Post, new Uri(server, "/v1/plans"));
    request.Headers.TryAddWithoutValidation("Authorization", "Bearer " + key);
    request.Content = new ByteArrayContent(body);
    request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
    using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(5));
    using var reply = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, deadline.Token);
    if (reply.StatusCode != HttpStatusCode.OK)
        return Fail($"Planner returned HTTP {(int)reply.StatusCode}.");

    stage = "Expected a matching v1 JSON plan of at most 256 KiB.";
    if (reply.Content.Headers.ContentType?.MediaType != "application/json")
        return Fail(stage);
    using var stream = await reply.Content.ReadAsStreamAsync(deadline.Token);
    byte[] result = await ReadBounded(stream, 256 * 1024, deadline.Token);
    using var document = JsonDocument.Parse(result);
    if (!Matches(document.RootElement, model)) return Fail(stage);
    Console.WriteLine(JsonSerializer.Serialize(document.RootElement));
    return 0;
}
catch (OperationCanceledException) { return Fail("Planner request timed out."); }
catch (Exception) { return Fail(stage); }
