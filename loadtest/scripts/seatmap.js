import http from "k6/http";
import { check } from "k6";
import { createOpenShowtime, waitOpen, BASE_URL, TREND_STATS, summaryFile } from "./lib.js";

const ROWS = parseInt(__ENV.ROWS || "20");
const COLS = parseInt(__ENV.COLS || "25");

export const options = {
  setupTimeout: "120s",
  summaryTrendStats: TREND_STATS,
  scenarios: {
    warmup: { executor: "constant-vus", vus: 10, duration: __ENV.WARMUP || "5s", exec: "read", tags: { phase: "warmup" } },
    seatmap: { executor: "constant-vus", vus: parseInt(__ENV.VUS || "50"), duration: __ENV.DURATION || "30s", startTime: __ENV.WARMUP || "5s", exec: "read", tags: { phase: "measure" } },
  },
  thresholds: { "http_req_duration{phase:measure}": ["max>=0"], "http_req_failed{phase:measure}": ["rate>=0"], "http_reqs{phase:measure}": ["count>=0"] },
};

export function setup() {
  const showtimeId = createOpenShowtime(ROWS, COLS, "bench-seatmap");
  waitOpen(showtimeId, 30);
  return { showtimeId, t0: Date.now() };
}

export function read(data) {
  const response = http.get(`${BASE_URL}/api/tickets/showtimes/${data.showtimeId}/seats`);
  check(response, { "200": (r) => r.status === 200 });
}

export function handleSummary(summary) {
  summary.window_seconds = (Date.now() - summary.setup_data.t0) / 1000 - parseFloat(__ENV.WARMUP || "5s");
  return { [summaryFile("seatmap")]: JSON.stringify(summary, null, 2) };
}
