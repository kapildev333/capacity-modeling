// One independently scheduled iteration sends exactly one loopback request.
import http from 'k6/http';

const port = Number(__ENV.LAB_PORT);
const rate = Number(__ENV.LAB_RATE);
const seconds = Number(__ENV.LAB_SECONDS);
if (!(Number.isInteger(port) && port > 0 && port < 65536 &&
      Number.isInteger(rate) && rate > 0 && rate <= 100 &&
      Number.isInteger(seconds) && seconds >= 1 && seconds <= 300)) {
  throw new Error('Use python -m labs.measure to set bounded lab inputs');
}

export const options = {
  scenarios: {
    load: {
      executor: 'constant-arrival-rate',
      rate,
      timeUnit: '1s',
      duration: seconds + 's',
      preAllocatedVUs: 48,
      maxVUs: 48,
      gracefulStop: '3s',
    },
  },
  maxRedirects: 0,
  discardResponseBodies: true,
};

export default function () {
  http.get('http://127.0.0.1:' + port + '/job', {timeout: '2s'});
}

export function handleSummary(data) {
  const m = data.metrics;
  return {
    stdout: JSON.stringify({
      sent: m.http_reqs.values.count,
      completed: m.iterations.values.count,
      dropped: m.dropped_iterations ? m.dropped_iterations.values.count : 0,
      p95_ms: m.http_req_duration.values['p(95)'],
      error_fraction: m.http_req_failed.values.rate,
      mean_ms: m.http_req_duration.values.avg,
    }),
  };
}
