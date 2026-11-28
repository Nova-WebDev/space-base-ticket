import exec from "k6/execution";
import { Counter } from "k6/metrics";
import { createOpenShowtime, waitOpen, reserve, TREND_STATS, summaryFile } from "./lib.js";

const HALLS = parseInt(__ENV.HALLS || "40");
const ROWS = parseInt(__ENV.ROWS || "25");
const COLS = parseInt(__ENV.COLS || "25");
const ITERATIONS = parseInt(__ENV.ITERATIONS || "20000");
const accepted = new Counter("reserve_202");
const rejected = new Counter("reserve_not_202");

export const options = {
  setupTimeout: "300s",
  summaryTrendStats: TREND_STATS,
  scenarios: {
    spread: { executor: "shared-iterations", vus: parseInt(__ENV.VUS || "50"), iterations: ITERATIONS, maxDuration: "5m" },
  },
  thresholds: { "http_req_duration{name:reserve}": ["max>=0"], "http_req_failed{name:reserve}": ["rate>=0"], "http_reqs{name:reserve}": ["count>=0"] },
};

export function setup() {
  if (ITERATIONS > HALLS * ROWS * COLS) {
    throw new Error("more iterations than seats");
  }
  const halls = [];
  for (let i = 0; i < HALLS; i++) {
    halls.push(createOpenShowtime(ROWS, COLS, `bench-spread-${i}`));
  }
  halls.forEach((id) => waitOpen(id, 60));
  return { halls, t0: Date.now() };
}

export default function (data) {
  const index = exec.scenario.iterationInTest;
  const hall = data.halls[index % HALLS];
  const seat = Math.floor(index / HALLS);
  const row = 1 + Math.floor(seat / COLS);
  const col = 1 + (seat % COLS);
  const response = reserve(hall, `bench-${index}`, [[row, col]], { name: "reserve" });
  if (response.status === 202) {
    accepted.add(1);
  } else {
    rejected.add(1);
  }
}

export function handleSummary(summary) {
  summary.window_seconds = (Date.now() - summary.setup_data.t0) / 1000;
  return { [summaryFile("reserve_spread")]: JSON.stringify(summary, null, 2) };
}
