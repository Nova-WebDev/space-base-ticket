import http from "k6/http";
import { Counter } from "k6/metrics";
import { createOpenShowtime, waitOpen, reserve, BASE_URL, TREND_STATS, summaryFile } from "./lib.js";

const ROWS = parseInt(__ENV.ROWS || "5");
const COLS = parseInt(__ENV.COLS || "10");
const accepted = new Counter("reserve_202");
const conflicted = new Counter("reserve_409");
const other = new Counter("reserve_other");

export const options = {
  setupTimeout: "120s",
  summaryTrendStats: TREND_STATS,
  scenarios: {
    hot: { executor: "constant-vus", vus: parseInt(__ENV.VUS || "50"), duration: __ENV.DURATION || "30s" },
  },
  thresholds: { "http_req_duration{name:reserve}": ["max>=0"], "http_req_failed{name:reserve}": ["rate>=0"], "http_reqs{name:reserve}": ["count>=0"], "http_req_duration{name:cancel}": ["max>=0"] },
};

export function setup() {
  const showtimeId = createOpenShowtime(ROWS, COLS, "bench-hot");
  waitOpen(showtimeId, 30);
  return { showtimeId, t0: Date.now() };
}

function randomSeats() {
  const count = 1 + Math.floor(Math.random() * 4);
  const chosen = new Set();
  while (chosen.size < count) {
    chosen.add(`${1 + Math.floor(Math.random() * ROWS)}-${1 + Math.floor(Math.random() * COLS)}`);
  }
  return [...chosen].map((key) => key.split("-").map(Number));
}

export default function (data) {
  const userId = `bench-${__VU}-${__ITER}`;
  const response = reserve(data.showtimeId, userId, randomSeats(), { name: "reserve" });
  if (response.status === 202) {
    accepted.add(1);
    http.del(`${BASE_URL}/api/tickets/reservations/${response.json("reservation_id")}`, null, { headers: { "X-User-Id": userId }, tags: { name: "cancel" } });
  } else if (response.status === 409) {
    conflicted.add(1);
  } else {
    other.add(1);
  }
}

export function handleSummary(summary) {
  summary.window_seconds = (Date.now() - summary.setup_data.t0) / 1000;
  return { [summaryFile("reserve_hot")]: JSON.stringify(summary, null, 2) };
}
