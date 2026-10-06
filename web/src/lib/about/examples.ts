// Synthetic, seeded data for the About page's example figures. Shapes match the API types so the
// real chart components draw them; values are invented but plausible (one line, one day, one stop).

import type { Gap, Health, Mode, NetworkLine, RouteDay, Segment, StationView, TripStop, VehicleView } from "../api";
import { buildSeries, type Series } from "../series";
import type { Filters } from "../stats";

// mulberry32: the same figures on every load
function rng(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const R = rng(20260921);
const gauss = () => Math.sqrt(-2 * Math.log(1 - R())) * Math.cos(2 * Math.PI * R());
const H = 3600;
/** Morning and evening peaks, 0..1. */
const peak = (t: number) => Math.exp(-(((t / H - 8) / 1.4) ** 2)) + 0.9 * Math.exp(-(((t / H - 17.3) / 1.7) ** 2));

const DATE = "2026-09-22";
const ORIGIN = Date.parse(DATE + "T00:00:00-06:00") / 1000;
const SCOPE = { from: DATE, to: DATE, days: [DATE], h: [3, 27] as [number, number], modes: ["bus", "lrt", "streetcar", "rail"] as Mode[],
  dows: [], early_s: -60, late_s: 300 };
const OUTAGE: Gap = [13.4 * H, 14.1 * H];

// ---------------------------------------------------------------- network

export const hours = Array.from({ length: 20 }, (_, i) => i + 5);
export const heatModes: Mode[] = ["bus", "lrt", "rail"];
export const heat = ["all", ...heatModes].flatMap((mode) => hours.map((h) => {
  const base = mode === "rail" ? 20 : mode === "lrt" ? 45 : 70;
  const n = h < 6 || h > 22 ? 10 + Math.round(R() * 8) : 200;
  const median = base + 160 * peak(h * H) * (mode === "rail" ? 0.4 : 1) + 25 * gauss();
  return { mode: mode as Mode | "all", h, n, median, otp: Math.max(0.5, 0.95 - median / 900) };
}));

export const modeBars = [
  { mode: "bus", early: 0.06, late: 0.19, median: 94 },
  { mode: "lrt", early: 0.04, late: 0.08, median: 41 },
  { mode: "rail", early: 0.02, late: 0.05, median: 22 },
] as const;

export const spark = hours.map((h) => (h < 6 ? null : 0.93 - 0.25 * peak(h * H) + 0.03 * gauss()));

export const fleet = Array.from({ length: 114 }, (_, k) => {
  const t = 5 * H + k * 600;
  const sched = Math.round(80 + 260 * peak(t) + (t < 22 * H ? 40 : 0));
  return { t, sched, actual: Math.max(0, Math.round(sched * (0.93 + 0.03 * gauss()))) };
});

// a toy network: two rail lines crossing downtown, a few bus lines; stations delayed toward the ends
const C = { lat: 40.7, lon: -111.9 };
const line = (id: string, a: [number, number], b: [number, number], n = 12): NetworkLine => ({
  route_id: id, direction_id: 0, color: null,
  coords: Array.from({ length: n + 1 }, (_, i) => [a[1] + ((b[1] - a[1]) * i) / n, a[0] + ((b[0] - a[0]) * i) / n + 0.01 * Math.sin(i)]),
});
export const netLines: NetworkLine[] = [
  line("701", [C.lat + 0.12, C.lon + 0.02], [C.lat - 0.16, C.lon - 0.01]),
  line("703", [C.lat + 0.02, C.lon - 0.2], [C.lat - 0.05, C.lon + 0.14]),
  line("2", [C.lat + 0.1, C.lon - 0.12], [C.lat - 0.1, C.lon + 0.1]),
  line("9", [C.lat + 0.06, C.lon + 0.12], [C.lat - 0.12, C.lon - 0.14]),
  line("35", [C.lat - 0.02, C.lon - 0.18], [C.lat - 0.02, C.lon + 0.16]),
];
export const netRail = new Set(["701", "703"]);
export const netStations = netLines.flatMap((l, j) => l.coords.filter((_, i) => i % 2 === 0).map(([lon, lat], i) => {
  const far = Math.hypot(lat - C.lat, lon - C.lon) / 0.18;
  return { id: `${j}-${i}`, name: "", lat, lon, n: 20 + Math.round(R() * 400), median: (netRail.has(l.route_id) ? 20 : 60) + 380 * far * far + 30 * gauss() };
}));

// ---------------------------------------------------------------- route (one direction, one day)

const NS = 14;
const routeStations = Array.from({ length: NS }, (_, i) => ({
  station_id: String(i), name: ["Airport", "1940 W North Temple", "Power", "Fairpark", "Jackson / Euclid", "North Temple Bridge",
    "Arena", "City Center", "Gallivan Plaza", "Courthouse", "900 South", "Ballpark", "Central Pointe", "Millcreek"][i], lat: 0, lon: 0,
}));
// scheduled running time to each station (s); the timetable is a little tight downtown at peak
const RUN = Array.from({ length: NS }, (_, i) => i * 150 + (i > 6 ? 60 : 0));
const trips: RouteDay["marey"]["trips"] = [];
const schedOnly: RouteDay["marey"]["sched_only"] = [];
for (let dep = 5.5 * H, k = 0; dep < 22 * H; dep += peak(dep) > 0.5 ? 600 : 900, k++) {
  const sched = RUN.map((r, i) => [i, dep + r] as [number, number]);
  let d = 20 * gauss();
  const obs: [number, number, number][] = [];
  for (let i = 1; i < NS; i++) {
    d = Math.max(-90, d + (i >= 6 && i <= 10 ? 40 * peak(dep) + 15 * gauss() : 8 * gauss()));
    const t = dep + RUN[i] + d;
    if (!(t > OUTAGE[0] && t < OUTAGE[1])) obs.push([i, t, d]);
  }
  if (k === 23) schedOnly.push({ trip_id: `T${k}`, sched });
  else trips.push({ trip_id: `T${k}`, vehicle: String(1100 + (k % 9)), obs, sched });
}
// bunching in the evening peak: one trip runs late enough to catch the next
{
  const t = trips.find((x) => x.sched[0][1] >= 17 * H)!;
  t.obs = t.obs.map(([i, a, d]) => [i, a + i * 45, d + i * 45]);
}
const acc: RouteDay["acc"] = routeStations.map((_, i) => {
  const ds = trips.flatMap((t) => t.obs.filter((o) => o[0] === i).map((o) => o[2])).sort((a, b) => a - b);
  const q = (p: number) => (ds.length ? ds[Math.floor(p * (ds.length - 1))] : null);
  return { i, n: ds.length, median: q(0.5), p10: q(0.1), p90: q(0.9),
    dwell: i && i < NS - 1 ? 20 + (i === 7 ? 45 : 0) + Math.round(8 * R()) : null, sdwell: i === 7 ? 30 : i && i < NS - 1 ? 15 : null };
});
const runtimeTrips = trips.filter((t) => t.obs.some((o) => o[0] === 1) && t.obs.some((o) => o[0] === NS - 1)).map((t) => {
  const a = t.obs.find((o) => o[0] === 1)!, b = t.obs.find((o) => o[0] === NS - 1)!;
  return { t: t.sched[1][1], obs: b[1] - a[1], sched: t.sched[NS - 1][1] - t.sched[1][1], date: DATE };
});
// headways at City Center (7)
const HW = 7;
const hwObs = trips.map((t) => t.obs.find((o) => o[0] === HW)).filter((o) => o != null).map((o) => [o[1], o[1] - o[2]]).sort((a, b) => a[0] - b[0]);
const hwUnseen = schedOnly.map((t) => t.sched[HW][1]);
const hwGaps = hwObs.slice(1).map(([b, sb], k) => {
  const [a, sa] = hwObs[k];
  return { t: b, h: b - a, s: sb - sa, spans_missing: hwUnseen.some((u) => sa < u && u < sb) || (a < OUTAGE[1] && b > OUTAGE[0]) };
});
const clean = hwGaps.filter((g) => !g.spans_missing && g.s > 0);
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
const Hs = clean.map((g) => g.h), Ss = clean.map((g) => g.s);
const mean = sum(Hs) / Hs.length;

export const routeDay: RouteDay = {
  scope: { ...SCOPE, h: [15, 20] },   // the time-space panel: the evening peak only
  route: { route_id: "701", route_short_name: "701", route_long_name: "Example Line", route_color: null, route_text_color: null, route_type: 0, mode: "lrt" },
  direction_id: 0, directions: [{ direction_id: 0, headsign: "Millcreek" }], feed_version: null, feeds: [],
  stations: routeStations,
  kpi: { n: 0, otp: null, early: null, late: null, median: null, p10: null, p90: null, trips_obs: 0, trips_sched: 0, rt_obs: null, rt_sched: null, rt_n: 0, ewt: null, hw_n: 0 },
  acc,
  runtime: { from: 1, to: NS - 1, trips: runtimeTrips },
  marey: { date: DATE, origin: ORIGIN, gaps: [OUTAGE], no_rt: [0], trips, sched_only: schedOnly },
  headways: {
    station: HW,
    sched: trips.map((t) => ({ t: t.sched[HW][1], observed: true })).concat(hwUnseen.map((t) => ({ t, observed: false })))
      .filter((s) => !(s.t > OUTAGE[0] && s.t < OUTAGE[1])).sort((a, b) => a.t - b.t),
    obs: hwGaps,
    stats: { n: clean.length, bunched: clean.filter((g) => g.h < g.s / 4).length, gaps: clean.filter((g) => g.h > 1.5 * g.s).length,
      ewt: sum(Hs.map((h) => h * h)) / (2 * sum(Hs)) - sum(Ss.map((s) => s * s)) / (2 * sum(Ss)),
      cv: Math.sqrt(sum(Hs.map((h) => (h - mean) ** 2)) / Hs.length) / mean, not_seen: hwUnseen.length, scheduled: trips.length + hwUnseen.length },
  },
};
export const routeGaps: Gap[] = [OUTAGE];

// ---------------------------------------------------------------- compare: two segments over five weeks

function segment(seed: number, base: number, peakAdd: number, spread: number, from: string, to: string): Segment {
  const r = rng(seed);
  const g = () => Math.sqrt(-2 * Math.log(1 - r())) * Math.cos(2 * Math.PI * r());
  const o: Segment["observed"] = { depart: [], date: [], dow: [], minute: [], dur: [], sched_dur: [], dep_delay: [], trip_id: [], vehicle_id: [] };
  const s: Segment["scheduled"] = { minute: [], dow: [], dur: [], weight: [] };
  for (let day = 0; day < 35; day++) {
    const dt = new Date(Date.UTC(2026, 7, 18 + day));
    const date = dt.toISOString().slice(0, 10), dow = (dt.getUTCDay() + 6) % 7;
    const wk = dow < 5;
    for (let m = 6 * 60; m < 22 * 60; m += wk ? 15 : 30) {
      const sched = base + peakAdd * 0.6 * peak(m * 60) * (wk ? 1 : 0.3);
      if (day === 0) s.minute.push(m), s.dow.push(dow), s.dur.push(Math.round(sched)), s.weight.push(5);
      if (r() < 0.12) continue;    // not observed
      const dur = base + peakAdd * peak(m * 60) * (wk ? 1 : 0.3) + spread * Math.abs(g()) * (1 + peak(m * 60)) + (r() < 0.01 ? 900 : 0);
      o.depart.push(0); o.date.push(date); o.dow.push(dow); o.minute.push(m + Math.round(4 * g())); o.dur.push(Math.round(dur));
      o.sched_dur.push(Math.round(sched)); o.dep_delay.push(null); o.trip_id.push(`${seed}-${day}-${m}`); o.vehicle_id.push(null);
    }
  }
  const st = (name: string) => ({ station_id: "", name, lat: 0, lon: 0 });
  return { route_id: "", from: st(from), to: st(to), directions: [0], stations: [], geometry: [], observed: o, scheduled: s };
}
export const cmpFilters: Filters = { range: "", from: null, to: null, dows: [], hourFrom: 3, hourTo: 27, trim: true, bin: 60 };
export const cmpSeries: Series[] = [
  buildSeries({ id: 1, slot: 0, routeId: "", directionId: 0, from: null, to: null }, segment(1, 17 * 60, 7 * 60, 90, "Central Pointe", "City Center"), "701", cmpFilters),
  buildSeries({ id: 2, slot: 1, routeId: "", directionId: 0, from: null, to: null }, segment(2, 21 * 60, 3 * 60, 40, "Central Pointe", "City Center"), "2", cmpFilters),
];

// ---------------------------------------------------------------- station

export const stationHours = hours.map((h) => ({ h, bus: Math.round(18 + 22 * peak(h * H) + 3 * gauss()), lrt: h < 23 ? 8 + Math.round(4 * peak(h * H)) : 4 }))
  .map((x) => (x.h === 13 ? { h: x.h, bus: Math.round(x.bus * 0.4), lrt: Math.round(x.lrt * 0.4) } : x));
export const stationColors: Record<Mode, string> = { lrt: "var(--ink)", streetcar: "var(--line-720)", rail: "var(--line-750)", bus: "var(--muted)" };
export const xferEvents: NonNullable<StationView["xfer"]>["events"] = [];
for (let t = 6 * H + 300; t < 21 * H; t += 1800) {
  const slack = 360 + Math.round(120 * R());
  const late = 200 * peak(t) + 60 * gauss();
  const seen = R() > 0.1;
  xferEvents.push({ from_trip: "", to_trip: "", arr_sched: t, dep_sched: t + slack, arr_obs: seen ? t + late : null,
    dep_obs: seen ? t + slack + 30 * gauss() : null, slack_sched: slack, slack_obs: seen ? Math.round(slack - late) : null });
}

// ---------------------------------------------------------------- trip

const tripDep = 17 * H + 600;
let td = 10;
export const tripStops: TripStop[] = Array.from({ length: 24 }, (_, i) => {
  const sched = tripDep + i * 110;
  if (i) td += i > 8 && i < 15 ? 35 + 20 * gauss() : -8 + 12 * gauss();
  const observed = i > 0 && i !== 17;
  const a = Math.PI * 0.9 * (i / 23);
  return { seq: i + 1, stop_id: String(i), name: `Stop ${i + 1}`, station_id: null, sched, sdwell: 0, timepoint: null,
    obs: observed ? sched + td : null, delay: observed ? Math.round(td) : null, dwell: observed ? 10 + Math.round(20 * R()) : null,
    lead: observed ? -30 : null, observed, lat: C.lat + 0.05 * Math.sin(a), lon: C.lon - 0.07 + 0.1 * (i / 23) };
});
export const tripGps: [number, number, number, number | null][] = [];
for (let t = tripDep - 120; t < tripStops.at(-1)!.sched! + td + 120; t += 30) {
  const f = Math.min(1, Math.max(0, (t - tripDep) / (23 * 110 + td)));
  const a = Math.PI * 0.9 * f;
  const slow = f > 0.37 && f < 0.63;
  tripGps.push([t, C.lat + 0.05 * Math.sin(a) + 0.0006 * gauss(), C.lon - 0.07 + 0.1 * f, Math.max(0, (slow ? 4 : 12) + (slow ? 2 : 5) * gauss())]);
}

// ---------------------------------------------------------------- vehicle

export const vehicleTrips: VehicleView["trips"] = [];
{
  let d = 0;
  for (let k = 0, t = 6 * H; k < 8; k++, t += 95 * 60) {
    const dur = 75 * 60, end = t + dur;
    const dFirst = k === 0 ? 30 : Math.max(0, d - 5 * 60);   // recovery time in the layover absorbs up to 5 min
    d = dFirst + (k === 4 ? 13 * 60 : k === 5 ? 6 * 60 : 60 + 60 * R());
    vehicleTrips.push({ trip_id: `V${k}`, route_id: "2", short: "2", color: null, mode: "bus", head: k % 2 ? "Downtown" : "University",
      block_id: "B1", sched_start: t, sched_end: end, obs_start: t + dFirst, obs_end: end + d, d_first: dFirst, d_last: d, n: 30,
      swapped_with: [], in_gap: false });
  }
}

// ---------------------------------------------------------------- health

export const healthSeries: Health["series"] = { ts: [], veh: [], su: [], lag: [], err: [] };
export const healthGaps: [number, number][] = [[ORIGIN + OUTAGE[0], ORIGIN + OUTAGE[1]]];
for (let t = ORIGIN + 5 * H; t < ORIGIN + 23 * H; t += 120) {
  if (t > healthGaps[0][0] && t < healthGaps[0][1]) continue;
  const p = peak(t - ORIGIN);
  healthSeries.ts.push(t);
  healthSeries.veh.push(Math.round(200 + 250 * p + 8 * gauss()));
  healthSeries.su.push(Math.round(2500 + 3000 * p + 100 * gauss()));
  healthSeries.lag.push(Math.max(2, 8 + 3 * gauss()));
  healthSeries.err.push(R() < 0.01 ? 1 : 0);
}
