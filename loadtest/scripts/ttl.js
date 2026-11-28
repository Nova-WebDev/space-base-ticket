import http from "k6/http";
import { check, sleep } from "k6";
import { createOpenShowtime, waitOpen, BASE_URL, TREND_STATS, summaryFile } from "./lib.js";

const ROWS = parseInt(__ENV.ROWS || "50");
const COLS = parseInt(__ENV.COLS || "50");

export const options = {
  setupTimeout: "120s",
  summaryTrendStats: TREND_STATS,
  scenarios: {
    steady: { executor: "constant-arrival-rate", rate: parseInt(__ENV.RATE || "20"), timeUnit: "1s", duration: __ENV.DURATION || "45s", preAllocatedVUs: 20, maxVUs: 100 },
  },
  thresholds: { "http_req_duration{name:seatmap}": ["max>=0"], "http_req_failed{name:seatmap}": ["rate>=0"] },
};

export function setup() {
  const showtimeId = createOpenShowtime(ROWS, COLS, "bench-ttl");
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    const response = http.get(`${BASE_URL}/api/admin/showtimes/${showtimeId}`, { tags: { phase: "setup" } });
    if (response.status === 200 && response.json("status") === "open") {
      return { showtimeId, t0: Date.now() };
    }
    sleep(0.2);
  }
  throw new Error("ttl showtime did not open");
}

export default function (data) {
  const response = http.get(`${BASE_URL}/api/tickets/showtimes/${data.showtimeId}/seats`, { tags: { name: "seatmap" } });
  check(response, { "200": (r) => r.status === 200 });
}

export function handleSummary(summary) {
  summary.window_seconds = (Date.now() - summary.setup_data.t0) / 1000;
  return { [summaryFile("ttl")]: JSON.stringify(summary, null, 2) };
}
