<script lang="ts">
  // Colophon and method: sources, measurement, storage, and how each chart is derived and read.
  import { app } from "../lib/app.svelte";
  import { router } from "../lib/router.svelte";
  import { dateLabel, MINUS } from "../lib/format";
  import ScopeBar from "../lib/ui/ScopeBar.svelte";
  import pkg from "../../package.json";
  import Legend from "../lib/ui/Legend.svelte";
  import Sparkline from "../lib/ui/Sparkline.svelte";
  import HourHeat from "../lib/charts/HourHeat.svelte";
  import FleetChart from "../lib/charts/FleetChart.svelte";
  import NetMap from "../lib/charts/NetMap.svelte";
  import RouteStrip from "../lib/charts/RouteStrip.svelte";
  import RouteRuntime from "../lib/charts/RouteRuntime.svelte";
  import RouteHeadways from "../lib/charts/RouteHeadways.svelte";
  import StationArrivals from "../lib/charts/StationArrivals.svelte";
  import StationTransfer from "../lib/charts/StationTransfer.svelte";
  import TripDelayProfile from "../lib/charts/TripDelayProfile.svelte";
  import TripSpeed from "../lib/charts/TripSpeed.svelte";
  import TripGps from "../lib/charts/TripGps.svelte";
  import VehicleGantt from "../lib/charts/VehicleGantt.svelte";
  import HealthPolls from "../lib/charts/HealthPolls.svelte";
  import StatsTable from "../lib/compare/StatsTable.svelte";
  import TodCell from "../lib/compare/TodCell.svelte";
  import Ecdf from "../lib/compare/Ecdf.svelte";
  import BoxStrip from "../lib/compare/BoxStrip.svelte";
  import HourLines from "../lib/compare/HourLines.svelte";
  import Weekday from "../lib/compare/Weekday.svelte";
  import Daily from "../lib/compare/Daily.svelte";
  import { durDomain, hourDomain, tickDur, tickSigned } from "../lib/compare/util";
  import * as ex from "../lib/about/examples";

  const REPO = "https://github.com/sohambagchi/uta";
  const obs = $derived(app.status?.observed);
  const n = (x: number | undefined | null) => (x == null ? "—" : x.toLocaleString());

  type Plot = { page: string; href: string; q: string; fig?: string; shows: string; derived: string; read: string };
  const PLOTS: Plot[] = [
    // Network
    { page: "Network", href: "network", q: "How punctual is each mode?", fig: "modes",
      shows: "Per mode, the share of stop arrivals early, on time and late, as a stacked bar, with the median delay.",
      derived: `Observed visits in scope, classified by delay d: early d < ${MINUS}60 s, on time ${MINUS}60 ≤ d ≤ 300 s, late d > 300 s.`,
      read: "Wider grey middle is better. Early departures are a failure too: a rider who arrives on time misses the vehicle." },
    { page: "Network", href: "network", q: "When is service latest?", fig: "heat",
      shows: "Heatmap, mode × hour of arrival, coloured by median delay.",
      derived: "Median of d over the observed visits in each cell. Cells with fewer than 15 visits are hatched.",
      read: "Rows are modes, columns are clock hours. Look for columns that darken across every mode (network-wide peaks) versus a single row." },
    { page: "Network", href: "network", q: "Which routes are running worst and best?",
      shows: "The eight routes with the lowest and the highest on-time share.",
      derived: "On-time share at stops per route over the scope; routes with fewer than 8 observed trips are not ranked.",
      read: "The ranking is of arrivals, not trips, so long routes weigh more stops. The sparkline beside each route is the on-time share by hour." },
    { page: "Network", href: "network", q: "How many vehicles were out, versus the timetable?", fig: "fleet",
      shows: "Vehicles in service (solid) and trips the timetable has running (dashed) every 10 min, on the last day of the scope.",
      derived: "A vehicle counts at time t if it sent a GPS ping carrying a trip within t ± 60 s. The timetable count is the number of trips with first departure ≤ t ≤ last arrival.",
      read: "A persistent gap below the dashed line is missed or unreported service. Hatched spans are collector outages, not missing vehicles." },
    { page: "Network", href: "network", q: "Where is delay generated?", fig: "netmap",
      shows: "Stations on a map, sized by observed visits and coloured by median delay.",
      derived: "Median d per station over the scope, for stations with at least 15 visits.",
      read: "Delay accumulates along a line, so a dark station downstream of pale ones marks where it is added. Click a station to open it." },
    // Routes
    { page: "Routes", href: "routes", q: "Routes table", fig: "spark",
      shows: "Every route by mode: on-time share, median delay, on-time share by hour, observed trips and visits.",
      derived: "The same statistics as the network ranking, per route. Hourly sparkline points need 5 visits.",
      read: "An index into the route pages; sort by eye for low on-time bars and dips in the sparkline." },
    // Route
    { page: "Route", href: "routes", q: "Where does it lose time?", fig: "strip",
      shows: "One station axis with three panels: median delay by station (p10–p90 band), a time-space (Marey) diagram of the last day, and median dwell against the timetable's.",
      derived: "Delay and dwell are pooled over the scope per station of this direction. The Marey diagram plots each trip's observed arrival (x) at each station (y); the dashed lines are the timetable. A loop that revisits a station is drawn in visit order.",
      read: "In the delay panel, the slope of the median line shows where delay is added (rising) or recovered (falling). In the Marey diagram steeper segments are slower; converging lines are bunching; lines right of their dashed twin are late." },
    { page: "Route", href: "routes", q: "Does the timetable give it enough time?", fig: "runtime",
      shows: "Observed end-to-end running time per trip by scheduled departure, with each trip's timetabled running time.",
      derived: "Running time from departure at station a to arrival at station b, where a and b are the outermost stations observed in at least half as many trips as the best-observed station. Only trips observed at both count.",
      read: "Dots persistently above the line mean the timetable is too tight for that time of day; below, too loose (vehicles will hold or run early)." },
    { page: "Route", href: "routes", q: "Are vehicles evenly spaced?", fig: "headways",
      shows: "Headway (gap between consecutive arrivals) at one station over the last day, against the scheduled headway.",
      derived: "Gaps H between consecutive observed arrivals; S the corresponding scheduled gap. Bunched: H < S/4. Gap: H > 1.5 S. Excess wait time EWT = ΣH²/2ΣH − ΣS²/2ΣS. CV = σ(H)/μ(H). A gap that spans a scheduled arrival that was not observed, or a collector outage, is excluded.",
      read: "EWT is the average extra wait of a rider arriving at random, caused by irregular spacing. It matters most on frequent routes, where riders do not consult the timetable." },
    { page: "Route", href: "routes", q: "How does each stop do?",
      shows: "Table of stations with visits, median delay, p10–p90 and median dwell against timetable dwell.",
      derived: "Per-station statistics of observed visits over the scope.",
      read: "The numeric form of the delay panel." },
    { page: "Route", href: "routes", q: "Which timetables has this route run?",
      shows: "GTFS feed versions the observed trips came from, with trip counts and first and last days.",
      derived: "trip_dim records each trip as it was when observed, including its feed version.",
      read: "Two or more versions make before/after comparisons possible." },
    // Compare
    { page: "Compare", href: "compare", q: "Travel time table", fig: "stats",
      shows: "Per segment (one route between two of its stations), the distribution of travel time.",
      derived: "Travel time = arrival at the second station − departure from the first, per trip. Median, mean, p10–p90, p95, sample standard deviation, CV = σ/μ, buffer index = (p95 − median)/median, timetable median, trips per week, and the median of observed − timetabled time. Optional removal of far outliers: outside [Q1 − 3 IQR, Q3 + 3 IQR].",
      read: "Buffer index is the extra time, as a fraction of the typical trip, a rider must allow to arrive on time 95% of the time." },
    { page: "Compare", href: "compare", q: "Does it take longer at some times of day?", fig: "tod",
      shows: "Small multiples, one per segment: every trip as a dot by departure time, with the per-bin median and p10–p90 band.",
      derived: "Trips grouped into bins of the chosen width; the median and band are drawn only for bins with 3 or more trips. Axes are shared across segments.",
      read: "The band's width is unpredictability; its height, slowness. Compare against the dashed timetable." },
    { page: "Compare", href: "compare", q: "How likely is each to make it in time?", fig: "ecdf",
      shows: "Empirical cumulative distribution of travel time per segment.",
      derived: "F(x) = share of trips with travel time ≤ x.",
      read: "Read up from a time budget to the probability of meeting it. Further left is faster; steeper is more predictable." },
    { page: "Compare", href: "compare", q: "What does the spread look like?", fig: "box",
      shows: "Box plot per segment over the individual trips.",
      derived: "Box p25–p75, tick at the median, whiskers to min and max, every trip as a dot.",
      read: "Dots beyond the box show whether the tail is a few incidents or a regular pattern." },
    { page: "Compare", href: "compare", q: "How predictable is it through the day? / Is it keeping to the timetable?", fig: "hourlines",
      shows: "Two line charts by time bin: p90 − p10 of travel time, and the median of observed − timetabled time.",
      derived: "Computed per bin with 3 or more trips.",
      read: "Above zero in the second chart is slower than timetabled." },
    { page: "Compare", href: "compare", q: "Is it slower on some days of the week? / Day by day", fig: "weekday",
      shows: "Median per weekday with the interquartile range, and median per service day.",
      derived: "A weekday is drawn once it has 3 service days of history; until then its progress is shown.",
      read: "Weekday effects need weeks of history; single days show incidents and timetable changes." },
    // Station
    { page: "Station", href: "stations", q: "When do vehicles arrive here?", fig: "arrivals",
      shows: "Observed arrivals per hour on the last day of the scope, stacked by mode, at all stops of the station.",
      derived: "Counts of observed visits by hour of arrival.",
      read: "The station's daily service profile; hatched hours are outages." },
    { page: "Station", href: "stations", q: "Would a connection have been made?", fig: "xfer",
      shows: "For a pair of routes, the slack of each scheduled connection by time of day: timetable (tick) and observed (dot).",
      derived: "For each scheduled arrival of route A, the next scheduled departure of route B 3–15 min later. Slack = departure of B − arrival of A. A connection is made when the observed slack is at least a 3 min walk.",
      read: "Red dots below the walk line are missed connections. The vertical stroke from tick to dot is how much the realised slack moved from the planned one." },
    { page: "Station", href: "stations", q: "How is each route doing here? / What happened?",
      shows: "Per route and direction: arrivals, on-time share, median delay and dwell; and a departure board of the past for the last day.",
      derived: "Observed visits at the station's stops; the board pairs each scheduled time with what was observed.",
      read: "Bays where every trip starts or ends have no realtime and show the timetable only." },
    // Trip
    { page: "Trip", href: "trips", q: "Where did this trip gain and lose time?", fig: "delayprof",
      shows: "Delay at each stop along one trip.",
      derived: "d = observed − scheduled arrival per observed stop.",
      read: "Rising segments lose time, falling ones recover it; flat is running to schedule." },
    { page: "Trip", href: "trips", q: "How fast was it moving? / Where was it, ping by ping?", fig: "speed",
      shows: "GPS speed over time with observed stop arrivals marked; and the GPS track on a map coloured by speed.",
      derived: "Pings (one per 30 s) of the vehicle(s) assigned to the trip, from 5 min before its start to 15 min after its end.",
      read: "Long low-speed stretches between stops are congestion or signals; at 30 s sampling, short stops are undercounted." },
    { page: "Trip", href: "trips", q: "Stop by stop",
      shows: "Timetable, observed arrival, delay, dwell and lead per stop.",
      derived: `lead = observed arrival − last sighting of the prediction; observed when ${MINUS}120 ≤ lead ≤ 15 s.`,
      read: "Faint rows have no observed time: first stops, stale predictions, or outages." },
    // Vehicle
    { page: "Vehicle", href: "trips", q: "What did this vehicle do all day?", fig: "gantt",
      shows: "Gantt chart: scheduled trips (dashed) above the observed trips (bars), end dots coloured by delay.",
      derived: "Trips assigned to the vehicle by TripUpdates (trip_vehicle); bars run from the first to the last observed stop.",
      read: "Gaps between bars are layovers or deadheads; a late end dot followed by a late start dot is delay carried into the next trip." },
    { page: "Vehicle", href: "trips", q: "Does lateness carry into the next trip?",
      shows: "For each consecutive pair of trips: arrival delay, layover and next departure delay.",
      derived: "Carried: arrived > 60 s late and left > 60 s late. Absorbed: arrived late, left within 60 s. On time: arrived within 60 s.",
      read: "Frequent carry-over means the layovers in the vehicle's schedule (block) are too short." },
    // Health
    { page: "Data health", href: "health", q: "Did the collector keep up?", fig: "health",
      shows: "Per poll: vehicles, stop updates, feed lag and errors over time.",
      derived: "The poll log; long ranges are reduced to per-interval medians. A gap of more than 120 s between polls is an outage.",
      read: "Every other page hatches the outages found here and leaves them out of rates." },
    { page: "Data health", href: "health", q: "Which routes are we seeing least of?",
      shows: "Per route, visits recorded against stop visits scheduled while the collector was polling.",
      derived: "Recorded / scheduled stop visits outside outages; lowest share first.",
      read: "First stops never have realtime; the rest of the shortfall (about a quarter) is not yet explained." },
    // Live
    { page: "Live", href: "live", q: "Live map",
      shows: "Every vehicle on a trip in the latest poll, pointing along its bearing.",
      derived: "VehiclePositions for position and bearing; colour is the TripUpdates predicted delay at the next stop. Refreshed every 10 s and animated between polls.",
      read: "Colour uses the delay scale of §4; it is a prediction, not an observation." },
  ];
  const SCHEMA = `FeedMessage
├─ header.timestamp                     snapshot time (epoch s)
└─ entity[]
   ├─ trip_update
   │  ├─ trip { trip_id, route_id, start_date }
   │  ├─ vehicle.id
   │  └─ stop_time_update[]
   │     └─ { stop_sequence, stop_id, arrival.time, departure.time }
   └─ vehicle
      ├─ trip { trip_id, route_id }, vehicle.id, timestamp
      └─ position { latitude, longitude, bearing, speed }`;
  const xdom = hourDomain(ex.cmpSeries.flatMap((s) => s.trips.map((t) => t.minute)));
  const ydom = durDomain(ex.cmpSeries.flatMap((s) => s.trips.map((t) => t.dur)));
  const MODE_NAME: Record<string, string> = { bus: "Bus", lrt: "TRAX", rail: "FrontRunner" };
  const pc = (x: number) => `${Math.round(x * 100)}%`;
  // figure numbers in reading order
  const FIG = new Map(PLOTS.filter((p) => p.fig).map((p, i) => [p.fig!, i + 1]));
  const PAGES = [...new Set(PLOTS.map((p) => p.page))];
  const DELAY_SCALE: [string, string][] = [
    ["var(--early)", `< ${MINUS}1:00`], ["var(--ontime)", "±1:00"], ["var(--late-1)", "+1–3"],
    ["var(--late-2)", "+3–5"], ["var(--late-3)", "+5–10"], ["var(--late-4)", "> +10"],
  ];
</script>

{#snippet figure(k: string)}
  {#if k === "modes"}
    <div class="modes">
      {#each ex.modeBars as m}
        {@const o = 1 - m.early - m.late}
        <span class="ml">{MODE_NAME[m.mode]}</span>
        <span class="stack"><i style:width="{m.early * 100}%" style:background="var(--early)"></i><i style:width="{o * 100}%" style:background="var(--ontime)"></i><i style:width="{m.late * 100}%" style:background="var(--late-3)"></i></span>
        <b>{pc(o)}</b>
      {/each}
    </div>
    <Legend items={[{ color: "var(--early)", label: "early >1 min" }, { color: "var(--ontime)", label: "on time" }, { color: "var(--late-3)", label: "late >5 min" }]} />
  {:else if k === "heat"}
    <HourHeat cells={ex.heat} hours={ex.hours} modes={ex.heatModes} />
    <Legend delay items={[{ color: "", label: "under 15 visits", kind: "hatch" }]} />
  {:else if k === "fleet"}
    <FleetChart fleet={ex.fleet} gaps={ex.routeGaps} />
    <Legend items={[{ color: "var(--ink)", label: "observed", kind: "line" }, { color: "var(--sched)", label: "timetable", kind: "dash" }, { color: "", label: "no data", kind: "hatch" }]} />
  {:else if k === "netmap"}
    <NetMap lines={ex.netLines} rail={ex.netRail} stations={ex.netStations} height={300} />
    <Legend delay />
  {:else if k === "spark"}
    <div class="sparkrow"><span class="muted">on time by hour, 05–24</span><Sparkline vals={ex.spark} w={220} h={44} lo={0.3} hi={1} /></div>
  {:else if k === "strip"}
    <RouteStrip r={ex.routeDay} color="var(--line-701)" />
    <Legend items={[{ color: "var(--line-701)", label: "observed trip", kind: "line" }, { color: "var(--sched)", label: "timetable", kind: "dash" }, { color: "", label: "no data", kind: "hatch" }]} />
  {:else if k === "runtime"}
    <RouteRuntime trips={ex.routeDay.runtime.trips} gaps={ex.routeGaps} color="var(--line-701)" />
    <Legend items={[{ color: "var(--line-701)", label: "observed", kind: "dot" }, { color: "var(--sched)", label: "trip timetable", kind: "line" }, { color: "var(--sched)", label: "median timetable", kind: "dash" }]} />
  {:else if k === "headways"}
    <RouteHeadways hw={ex.routeDay.headways!} gaps={ex.routeGaps} />
    <Legend items={[{ color: "var(--ink)", label: "observed gap", kind: "dot" }, { color: "var(--faint)", label: "spans an unseen arrival · excluded", kind: "ring" },
      { color: "var(--sched)", label: "scheduled", kind: "dash" }, { color: "var(--sunk)", label: "regular (¼–1.5×)" }, { color: "var(--late-3)", label: "not observed" }]} />
  {:else if k === "stats"}
    <StatsTable series={ex.cmpSeries} />
  {:else if k === "tod"}
    <div class="pair">{#each ex.cmpSeries as s (s.c.id)}<TodCell {s} bin={60} {xdom} {ydom} />{/each}</div>
  {:else if k === "ecdf"}
    <Ecdf series={ex.cmpSeries} />
  {:else if k === "box"}
    <BoxStrip series={ex.cmpSeries} />
  {:else if k === "hourlines"}
    <div class="pair"><HourLines series={ex.cmpSeries} bin={60} field="spread" {xdom} fmt={tickDur} /><HourLines series={ex.cmpSeries} bin={60} field="vsSched" {xdom} fmt={tickSigned} /></div>
  {:else if k === "weekday"}
    <div class="pair"><Weekday series={ex.cmpSeries} /><Daily series={ex.cmpSeries} /></div>
  {:else if k === "arrivals"}
    <StationArrivals hours={ex.stationHours} gaps={ex.routeGaps} colors={ex.stationColors} />
    <Legend items={[{ color: ex.stationColors.lrt, label: "TRAX" }, { color: ex.stationColors.bus, label: "Bus" }, { color: "", label: "no data", kind: "hatch" }]} />
  {:else if k === "xfer"}
    <StationTransfer events={ex.xferEvents} />
    <Legend items={[{ color: "var(--sched)", label: "timetable slack", kind: "line" }, { color: "var(--ink)", label: "made", kind: "dot" }, { color: "var(--late-3)", label: "missed", kind: "dot" }]} />
  {:else if k === "delayprof"}
    <TripDelayProfile stops={ex.tripStops} height={210} />
    <Legend delay items={[{ color: "var(--ink)", label: "delay at arrival", kind: "line" }]} />
  {:else if k === "speed"}
    <TripSpeed gps={ex.tripGps} stops={ex.tripStops} />
    <TripGps gps={ex.tripGps} stops={ex.tripStops} height={220} />
    <Legend items={[{ color: "var(--late-3)", label: "< 3 m/s" }, { color: "var(--late-1)", label: "3–10" }, { color: "var(--ink-2)", label: "10–18" }, { color: "var(--early)", label: "> 18 m/s" }]} />
  {:else if k === "gantt"}
    <VehicleGantt trips={ex.vehicleTrips} gaps={[]} date="2026-09-22" />
    <Legend delay items={[{ color: "var(--sched)", label: "scheduled", kind: "dash" }, { color: "var(--ink)", label: "observed" }]} />
  {:else if k === "health"}
    <HealthPolls series={ex.healthSeries} gaps={ex.healthGaps} />
  {/if}
{/snippet}

<ScopeBar crumbs={[["About", null]]} show={[]} />

<article class="about">
  <header class="colophon">
    <h1>UTA Transit Explorer</h1>
    <p class="lede">An observational record of Utah Transit Authority service, built from its public realtime feeds.</p>
    <dl class="meta">
      <dt>Author</dt><dd>Soham Bagchi</dd>
      <dt>Source</dt><dd><a href={REPO} target="_blank" rel="noopener">github.com/sohambagchi/uta</a></dd>
      <dt>Collecting since</dt><dd>21 Sep 2026, 15:28 MDT (first poll)</dd>
      <dt>Version</dt><dd class="mono">{pkg.version}</dd>
      <dt>History</dt><dd>{app.days.length} service days{#if obs?.first} · {dateLabel(obs.first)} – {dateLabel(obs.last ?? obs.first)}{/if}</dd>
      <dt>Observed</dt><dd>{n(obs?.n)} stop visits · {n(obs?.trips)} trips</dd>
      <dt>Timetable</dt><dd class="mono">{app.status?.gtfs_feed_version ?? "—"}</dd>
    </dl>
  </header>

  <nav class="toc" aria-label="Contents">
    <a href="#about-feeds">1 Source feeds</a><a href="#about-measure">2 Measurement</a><a href="#about-store">3 Storage</a>
    <a href="#about-conv">4 Conventions</a><a href="#about-plots">5 Charts</a>
  </nav>

  <section id="about-feeds">
    <h2><span class="num">1</span>Source feeds</h2>
    <p>UTA publishes three open GTFS endpoints; no key is required. UTA keeps no archive of the realtime feeds, so history exists only from when collection began, and a missed poll cannot be recovered.</p>
    <table class="tbl">
      <thead><tr><th>Feed</th><th>Format</th><th>Cadence</th><th>Content</th></tr></thead>
      <tbody>
        <tr><td>Static GTFS</td><td>zip of CSV</td><td>checked 6 h</td><td>routes, stops, trips, stop times, service calendar, shapes</td></tr>
        <tr><td>TripUpdates</td><td>GTFS-rt protobuf</td><td>≈ 10 s</td><td>per active trip, predicted arrival and departure at its current and upcoming stops</td></tr>
        <tr><td>VehiclePositions</td><td>GTFS-rt protobuf</td><td>≈ 10 s</td><td>per vehicle, position, bearing, speed and assigned trip</td></tr>
      </tbody>
    </table>
    <p>Each realtime response is a <code>FeedMessage</code>: a header with a snapshot timestamp and a list of entities. The fields used are:</p>
    <pre class="schema">{SCHEMA}</pre>
    <p>Three properties of UTA's feeds shape the method. (i) A stop leaves a trip's update once the vehicle has passed it. (ii) The first stop of a trip never appears, and nor, at some terminals, does the last. (iii) Two unsynchronised servers answer the same URL, so a response can be older than the previous one; snapshots whose timestamp does not advance are discarded.</p>
  </section>

  <section id="about-measure">
    <h2><span class="num">2</span>Measurement</h2>
    <p>The collector polls both realtime feeds every 10 s and tracks every (trip, stop) prediction in memory. When a stop leaves the feed, the <em>last</em> prediction seen for it was made as the vehicle was at the stop, and is taken as the observed time. Its reliability is measured by the lead:</p>
    <p class="eq"><var>lead</var> = <var>t</var><sub>predicted arrival</sub> − <var>t</var><sub>last sighting</sub></p>
    <p>A visit counts as <b>observed</b> when {MINUS}120 s ≤ <var>lead</var> ≤ +15 s. Checked against GPS, the vehicle is then a median of about 90 m from the stop at the recorded time; outside the window the record is an early-dropped or stale prediction. Visits outside the window are stored but excluded from every statistic.</p>
    <p>For an observed visit, <b>delay</b> <var>d</var> = observed − scheduled arrival, and <b>dwell</b> = observed departure − observed arrival. Scheduled times come from the timetable in force when the visit was recorded. Times belong to a GTFS <b>service day</b>, whose origin is noon − 12 h local time (America/Denver); trips after midnight carry hours 24–27.</p>
    <p>UTA's GTFS has no parent stations. Stops are grouped into <b>stations</b> when their normalised names match and they lie within 250 m, so bays of a hub and both sides of a street are one place (5,423 stops → about 3,290 stations).</p>
  </section>

  <section id="about-store">
    <h2><span class="num">3</span>Storage</h2>
    <p>A single SQLite database in WAL mode, written only by the collector and read by the server through read-only connections.</p>
    <div class="flow" aria-label="Write path">
      <div><b>poll</b><span>10 s</span></div><i>→</i>
      <div><b>in memory</b><span>in-flight visits</span></div><i>→</i>
      <div><b>visits_new</b><span>60 s out of feed; committed each 60 s</span></div><i>→</i>
      <div><b>visits</b><span>merged in key order each 6 h</span></div>
    </div>
    <table class="tbl">
      <thead><tr><th>Table</th><th>One row per</th><th>Notes</th></tr></thead>
      <tbody>
        <tr><td class="mono">visits</td><td>trip × stop visit</td><td>key (route, stop, day, trip, seq); arrival as seconds after the day's origin, delay, dwell, scheduled dwell, lead, update count. Integer keys replace ids. ≈ 58 B with indexes</td></tr>
        <tr><td class="mono">trip_<wbr>dim</td><td>trip version</td><td>route, direction, headsign, block, shape, service and feed version as observed, so history survives timetable changes</td></tr>
        <tr><td class="mono">trip_<wbr>vehicle</td><td>stretch of a trip on one vehicle</td><td>from TripUpdates; two rows mean a mid-trip vehicle change</td></tr>
        <tr><td class="mono">gps_<wbr>recent / gps_<wbr>blocks</td><td>ping / (day, vehicle)</td><td>one ping per vehicle per 30 s; closed days sealed into delta-coded, zstd-compressed columnar blocks, ≈ 8 B a ping</td></tr>
        <tr><td class="mono">polls</td><td>poll</td><td>wall clock, feed timestamp, counts, error; source of outages</td></tr>
        <tr><td class="mono">routes, stops, trips, stop_<wbr>times, shapes</td><td>—</td><td>the current static GTFS, replaced on import; plus derived <span class="mono">stations</span> and <span class="mono">route_stops</span></td></tr>
      </tbody>
    </table>
    <p>A weekday (≈ 150k stop visits, 700k GPS pings) occupies 10–15 MB; the collector writes about 2 KB/s. Live vehicle state is rewritten every poll and so lives in a separate database on tmpfs. The server aggregates each service day's observed visits once into compact columns and caches them; a finished day never changes.</p>
  </section>

  <section id="about-conv">
    <h2><span class="num">4</span>Conventions</h2>
    <dl class="defs">
      <dt>Scope</dt><dd>Every page is filtered by service dates, weekdays, service hours and modes, held in the URL. Single-day views use the last day of the scope.</dd>
      <dt>On time</dt><dd>{MINUS}60 s ≤ <var>d</var> ≤ +300 s at a stop. On-time share is over stop arrivals, not trips.</dd>
      <dt>Quantiles</dt><dd>Linear interpolation between order statistics; p10–p90 is the central 80%.</dd>
      <dt>Minimum n</dt><dd>Binned statistics need 3 samples; heatmap cells 15; route rankings 8 trips. Smaller samples are hatched or omitted, and counts appear as <i>n</i> badges (amber when small).</dd>
      <dt>Outages</dt><dd>Any interval over 120 s without a poll. Drawn hatched on every time axis and excluded from rates, headways and coverage: a missing observation is not a missing vehicle.</dd>
      <dt>Delay colour</dt><dd class="scale">{#each DELAY_SCALE as [c, l]}<span><i style:background={c}></i>{l}</span>{/each}<span class="muted">min</span></dd>
      <dt>Timetable</dt><dd>Drawn grey and dashed wherever it is shown against observations.</dd>
    </dl>
  </section>

  <section id="about-plots">
    <h2><span class="num">5</span>Charts</h2>
    <p>Each chart is titled by the question it answers. For each: what it shows, how it is derived, and how to read it. The figures are drawn by the same components as the live pages, on synthetic data, and do not respond to the pointer.</p>
    {#each PAGES as pg, i}
      {@const plots = PLOTS.filter((p) => p.page === pg)}
      <h3><span class="num">5.{i + 1}</span><a href={router.href(plots[0].href)}>{pg}</a></h3>
      {#each plots as p}
        <div class="plot">
          <h4>{p.q}</h4>
          {#if p.fig}
            <figure aria-hidden="true">
              <div class="fig">{@render figure(p.fig)}</div>
              <figcaption><b>Fig. {FIG.get(p.fig)}.</b> Synthetic example.</figcaption>
            </figure>
          {/if}
          <dl>
            <dt>Shows</dt><dd>{p.shows}</dd>
            <dt>Derived</dt><dd>{p.derived}</dd>
            <dt>Read</dt><dd>{p.read}</dd>
          </dl>
        </div>
      {/each}
    {/each}
  </section>
</article>

<style>
  .about { max-width: 1100px; margin: 0 auto; padding: 20px 20px 64px; color: var(--ink); font-size: 14px; line-height: 1.55; }
  .colophon { border-bottom: 2px solid var(--ink); padding-bottom: 16px; }
  h1 { font-size: 30px; font-weight: 750; letter-spacing: -.02em; font-stretch: 88%; }
  .lede { color: var(--ink-2); margin-top: 4px; font-size: 15px; }
  .meta { display: grid; grid-template-columns: max-content 1fr; gap: 4px 18px; margin-top: 14px; font-size: 13px; }
  .meta dt { color: var(--muted); }
  .meta dd { margin: 0; font-variant-numeric: tabular-nums; }
  .toc { display: flex; flex-wrap: wrap; gap: 4px 16px; padding: 10px 0; border-bottom: 1px solid var(--border); font-size: 12.5px; }
  .toc a, h3 a { color: var(--ink-2); text-decoration: none; }
  .toc a:hover, h3 a:hover { color: var(--focus); text-decoration: underline; }
  section { padding-top: 22px; }
  section > p { margin: 8px 0; }
  h2 { font-size: 19px; font-weight: 700; letter-spacing: -.01em; margin-bottom: 6px; }
  h3 { font-size: 15px; font-weight: 700; margin: 22px 0 6px; padding-bottom: 4px; border-bottom: 1px solid var(--border); }
  h4 { font-size: 13.5px; font-weight: 650; margin-bottom: 4px; }
  .num { font-family: var(--mono); font-weight: 500; color: var(--muted); margin-right: 10px; font-size: .85em; }
  code, .mono, .schema { font-family: var(--mono); font-size: 12px; }
  code { background: var(--sunk); padding: 1px 4px; border-radius: 3px; }
  var { font-style: italic; font-family: Georgia, serif; }
  .eq { text-align: center; margin: 12px 0; font-size: 15px; }
  .schema { background: var(--panel); border: 1px solid var(--border); border-radius: 6px; padding: 12px 14px; overflow-x: auto; line-height: 1.5; color: var(--ink-2); }
  .tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; margin: 10px 0; }
  .tbl th { text-align: left; font-weight: 600; color: var(--muted); border-bottom: 1px solid var(--axis); padding: 5px 8px 5px 0; }
  .tbl td.mono { max-width: 170px; }
  .tbl td { border-bottom: 1px solid var(--grid); padding: 6px 8px 6px 0; vertical-align: top; }
  .flow { display: flex; align-items: stretch; flex-wrap: wrap; gap: 6px; margin: 12px 0; font-size: 12px; }
  .flow div { background: var(--panel); border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; display: flex; flex-direction: column; flex: 1 1 120px; }
  .flow b { font-family: var(--mono); font-weight: 600; }
  .flow span { color: var(--muted); }
  .flow i { align-self: center; color: var(--faint); font-style: normal; }
  .defs, .plot dl { display: grid; grid-template-columns: 92px 1fr; gap: 4px 14px; margin: 0; }
  .defs { margin-top: 8px; gap: 8px 14px; }
  dt { color: var(--muted); font-size: 12.5px; }
  dd { margin: 0; }
  .scale { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: center; font-size: 12px; font-variant-numeric: tabular-nums; }
  .scale span { display: inline-flex; align-items: center; gap: 5px; }
  .scale i { width: 12px; height: 12px; border-radius: 2px; display: inline-block; }
  .muted { color: var(--muted); }
  figure { margin: 8px 0 12px; padding: 12px 14px 8px; background: var(--panel); border: 1px solid var(--border); border-radius: 6px; }
  .fig { pointer-events: none; display: flex; flex-direction: column; gap: 8px; min-width: 0; overflow-x: auto; }
  figcaption { font-size: 11.5px; color: var(--muted); margin-top: 6px; }
  .pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }
  .modes { display: grid; grid-template-columns: 90px 1fr 44px; gap: 8px 10px; align-items: center; font-size: 12.5px; }
  .stack { display: flex; height: 14px; border-radius: 2px; overflow: hidden; }
  .stack i { display: block; height: 100%; }
  .modes b { text-align: right; font-variant-numeric: tabular-nums; }
  .sparkrow { display: flex; align-items: center; gap: 14px; font-size: 12px; }
  .plot { padding: 10px 0; border-bottom: 1px dashed var(--border); }
  .plot:last-child { border-bottom: none; }
  .plot dd { font-size: 13.5px; }
  @media (max-width: 600px) {
    .about { padding: 16px 16px 48px; }
    .defs, .plot dl { grid-template-columns: 1fr; gap: 0; }
    .plot dd, .defs dd { margin-bottom: 6px; }
    .tbl { display: block; overflow-x: auto; }
  }
</style>
