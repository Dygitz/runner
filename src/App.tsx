import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Database,
  Dumbbell,
  FileUp,
  Footprints,
  Gauge,
  LineChart as LineChartIcon,
  Loader2,
  RefreshCw,
  Save,
  Settings as SettingsIcon,
  Target,
  Trash2,
  Upload,
  Watch,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { TooltipContentProps, TooltipValueType } from "recharts";
import { backend, type UploadProgress, uploadAppleHealthExport } from "./lib/api";
import {
  formatDate,
  formatDistance,
  formatPace,
  formatRaceTime,
  formatSignedTime,
  formatZone,
  parseRaceTime,
} from "./lib/format";
import type {
  AppState,
  EstimateTimelinePoint,
  PaceZone,
  Run,
  Settings,
  Workout,
  WorkoutSegment,
} from "./lib/types";

type Screen = "dashboard" | "workout" | "calendar" | "upload" | "progress" | "settings" | "run";
type ReturnScreen = Exclude<Screen, "run">;
type HealthImportStatus = {
  phase: UploadProgress["phase"] | "done";
  percent: number | null;
  fileName: string;
};

const navItems: Array<{
  id: Screen;
  label: string;
  icon: typeof Activity;
}> = [
  { id: "dashboard", label: "Dashboard", icon: Gauge },
  { id: "workout", label: "Upcoming Workouts", icon: Dumbbell },
  { id: "calendar", label: "Calendar", icon: CalendarDays },
  { id: "upload", label: "Upload", icon: Upload },
  { id: "progress", label: "Progress", icon: LineChartIcon },
  { id: "settings", label: "Settings", icon: SettingsIcon },
];

const emptyStateLabel = "No runs imported yet";
const weekdayOptions = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const defaultRunDays = ["Tuesday", "Thursday", "Saturday", "Sunday"];
const estimateDistanceOptions = [
  { label: "1K", distanceKm: 1 },
  { label: "3K", distanceKm: 3 },
  { label: "5K", distanceKm: 5 },
] as const;

type EstimateDistanceOption = (typeof estimateDistanceOptions)[number];

function allPlannedWorkouts(state: AppState): Workout[] {
  const byId = new Map<string, Workout>();
  byId.set(state.todayWorkout.id, state.todayWorkout);
  for (const workout of state.plannedWorkouts ?? []) {
    byId.set(workout.id, workout);
  }
  return [...byId.values()];
}

function upcomingWorkouts(state: AppState): Workout[] {
  return allPlannedWorkouts(state)
    .filter((workout) => workout.date >= state.today)
    .sort((left, right) => left.date.localeCompare(right.date));
}

function findWorkout(state: AppState, workoutId: string | null): Workout | null {
  if (!workoutId) {
    return null;
  }
  return allPlannedWorkouts(state).find((workout) => workout.id === workoutId) ?? null;
}

function allRuns(state: AppState): Run[] {
  const byId = new Map<string, Run>();
  for (const run of state.calendarRuns ?? []) {
    byId.set(run.id, run);
  }
  for (const run of state.runs) {
    byId.set(run.id, run);
  }
  return [...byId.values()];
}

function findRun(state: AppState, runId: string | null): Run | null {
  if (!runId) {
    return null;
  }
  return allRuns(state).find((run) => run.id === runId) ?? null;
}

function workoutDateLabel(workout: Workout, today: string): string {
  if (workout.date === today) {
    return "Today";
  }
  const tomorrow = toISODate(addDays(dateFromISO(today), 1));
  if (workout.date === tomorrow) {
    return "Tomorrow";
  }
  return formatDate(workout.date);
}

function App() {
  const [activeScreen, setActiveScreen] = useState<Screen>("dashboard");
  const [selectedWorkoutId, setSelectedWorkoutId] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [workoutReturnScreen, setWorkoutReturnScreen] = useState<ReturnScreen>("workout");
  const [runReturnScreen, setRunReturnScreen] = useState<ReturnScreen>("calendar");
  const [state, setState] = useState<AppState | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [healthImportStatus, setHealthImportStatus] = useState<HealthImportStatus | null>(null);

  async function loadState() {
    setError(null);
    setLoading(true);
    try {
      setState(await backend("get_state"));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }

  async function runCommand(command: Parameters<typeof backend>[0], payload?: object) {
    setError(null);
    setBusy(true);
    try {
      setState(await backend(command, (payload ?? {}) as Record<string, unknown>));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  async function uploadHealthFile(file: File) {
    setError(null);
    setBusy(true);
    setHealthImportStatus({ phase: "uploading", percent: 0, fileName: file.name });
    try {
      setState(
        await uploadAppleHealthExport(file, (progress) =>
          setHealthImportStatus({ ...progress, fileName: file.name }),
        ),
      );
      setHealthImportStatus({ phase: "done", percent: 100, fileName: file.name });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      setHealthImportStatus(null);
    } finally {
      setBusy(false);
    }
  }

  async function importHealthPath(filePath: string) {
    setError(null);
    setBusy(true);
    setHealthImportStatus({ phase: "processing", percent: null, fileName: filePath });
    try {
      setState(await backend("import_health_export", { filePath }));
      setHealthImportStatus({ phase: "done", percent: 100, fileName: filePath });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
      setHealthImportStatus(null);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void loadState();
  }, []);

  if (loading && !state) {
    return (
      <main className="loading-screen">
        <Loader2 className="spin" size={28} />
        <span>Loading Runner</span>
      </main>
    );
  }

  if (!state) {
    return (
      <main className="loading-screen">
        <AlertTriangle size={28} />
        <span>{error ?? "Unable to load app state"}</span>
        <button className="primary-button" onClick={() => void loadState()}>
          <RefreshCw size={16} />
          Retry
        </button>
      </main>
    );
  }

  const selectedWorkout = findWorkout(state, selectedWorkoutId);
  const selectedRun = findRun(state, selectedRunId);
  const topBarTitle =
    activeScreen === "workout"
      ? selectedWorkout?.title ?? "Upcoming workouts"
      : activeScreen === "run"
        ? selectedRun
          ? `${formatDistance(selectedRun.distanceKm, state.settings.units)} run`
          : "Run details"
      : state.todayWorkout.title;

  function openWorkoutDetails(workout: Workout, returnScreen: ReturnScreen = "workout") {
    setSelectedWorkoutId(workout.id);
    setSelectedRunId(null);
    setWorkoutReturnScreen(returnScreen);
    setActiveScreen("workout");
  }

  function openRunDetails(run: Run, returnScreen: ReturnScreen = "calendar") {
    setSelectedRunId(run.id);
    setSelectedWorkoutId(null);
    setRunReturnScreen(returnScreen);
    setActiveScreen("run");
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <Footprints size={22} />
          </div>
          <div>
            <h1>Runner</h1>
          </div>
        </div>

        <nav className="nav-list" aria-label="Main navigation">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                className={`nav-item ${activeScreen === item.id ? "active" : ""}`}
                onClick={() => {
                  setActiveScreen(item.id);
                  setSelectedRunId(null);
                  if (item.id === "workout") {
                    setSelectedWorkoutId(null);
                    setWorkoutReturnScreen("workout");
                  }
                }}
                type="button"
              >
                <Icon size={18} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          <Database size={16} />
          <span title={state.dbPath}>Python + SQLite</span>
        </div>
      </aside>

      <main className="main">
        <TopBar state={state} busy={busy} title={topBarTitle} onRefresh={loadState} />
        {error ? (
          <div className="error-banner">
            <AlertTriangle size={16} />
            {error}
          </div>
        ) : null}

        {activeScreen === "dashboard" ? (
          <Dashboard
            state={state}
            onOpenWorkout={() => openWorkoutDetails(state.todayWorkout)}
            onOpenRun={(run) => openRunDetails(run, "dashboard")}
          />
        ) : null}
        {activeScreen === "workout" ? (
          <WorkoutScreen
            state={state}
            selectedWorkoutId={selectedWorkoutId}
            backLabel={workoutReturnScreen === "calendar" ? "Calendar" : "Upcoming workouts"}
            onSelectWorkout={(workoutId) => {
              setSelectedWorkoutId(workoutId);
              setWorkoutReturnScreen("workout");
            }}
            onBackToList={() => {
              setSelectedWorkoutId(null);
              setActiveScreen(workoutReturnScreen);
            }}
            onMarkWorkout={(workout, status, outcome) =>
              runCommand("mark_workout_completed", {
                date: workout.date,
                status,
                outcome,
              })
            }
          />
        ) : null}
        {activeScreen === "calendar" ? (
          <CalendarScreen
            state={state}
            onOpenWorkout={(workout) => openWorkoutDetails(workout, "calendar")}
            onOpenRun={(run) => openRunDetails(run, "calendar")}
          />
        ) : null}
        {activeScreen === "run" ? (
          <RunDetailScreen
            state={state}
            run={selectedRun}
            onBack={() => {
              setSelectedRunId(null);
              setActiveScreen(runReturnScreen);
            }}
          />
        ) : null}
        {activeScreen === "upload" ? (
          <UploadScreen
            state={state}
            busy={busy}
            uploadStatus={healthImportStatus}
            onImport={importHealthPath}
            onUploadFile={(file) => void uploadHealthFile(file)}
            onAddManualRun={(payload) => runCommand("add_manual_run", payload)}
            onOpenRun={(run) => openRunDetails(run, "upload")}
          />
        ) : null}
        {activeScreen === "progress" ? <ProgressScreen state={state} /> : null}
        {activeScreen === "settings" ? (
          <SettingsScreen
            state={state}
            busy={busy}
            onSave={(settings) => runCommand("save_settings", settings)}
            onDeleteData={() => runCommand("delete_all_data", { confirmation: "DELETE" })}
          />
        ) : null}
      </main>
    </div>
  );
}

function TopBar({
  state,
  busy,
  title,
  onRefresh,
}: {
  state: AppState;
  busy: boolean;
  title: string;
  onRefresh: () => Promise<void>;
}) {
  return (
    <header className="top-bar">
      <div>
        <p className="date-label">{formatDate(state.today)}</p>
        <h2>{title}</h2>
      </div>
      <div className="top-actions">
        <div className="status-chip">
          <CalendarDays size={15} />
          {state.daysUntilGoal} days to goal
        </div>
        <div className="status-chip">
          <Activity size={15} />
          {state.weeklySummary.runCount}/{state.settings.maxWeeklyRuns} runs
        </div>
        <button className="icon-button" onClick={() => void onRefresh()} type="button" aria-label="Refresh app data">
          <RefreshCw className={busy ? "spin" : ""} size={17} />
        </button>
      </div>
    </header>
  );
}

function Dashboard({
  state,
  onOpenWorkout,
  onOpenRun,
}: {
  state: AppState;
  onOpenWorkout: () => void;
  onOpenRun: (run: Run) => void;
}) {
  return (
    <section className="screen dashboard-grid">
      <div className="content-column">
        <section className="metric-grid">
          <MetricCard
            icon={Target}
            label="Goal"
            value={formatRaceTime(state.settings.goalTimeSec)}
            detail={`5K by ${formatDate(state.settings.goalDate)}`}
          />
          <MetricCard
            icon={Gauge}
            label="Current estimate"
            value={formatRaceTime(state.currentEstimate.estimated5kSec)}
            detail={state.currentEstimate.method}
          />
          <MetricCard
            icon={Clock3}
            label="Gap"
            value={formatSignedTime(state.gapSec)}
            detail={state.gapSec <= 0 ? "Goal pace unlocked" : "To close by race day"}
          />
          <MetricCard
            icon={Activity}
            label="This week"
            value={`${state.weeklySummary.runCount}/${state.settings.maxWeeklyRuns}`}
            detail={`${formatDistance(state.weeklySummary.distanceKm, state.settings.units)} complete`}
          />
        </section>

        <section className="panel workout-preview">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Next recommended workout</p>
              <h3>{state.todayWorkout.title}</h3>
            </div>
            <button className="primary-button" type="button" onClick={onOpenWorkout}>
              Open
              <ChevronRight size={16} />
            </button>
          </div>
          <p className="reason-text">{state.todayWorkout.reason}</p>
          <SegmentList segments={state.todayWorkout.segments} units={state.settings.units} />
        </section>

        <section className="panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Pace targets</p>
              <h3>Current fitness zones</h3>
            </div>
            <span className="muted-text">
              5K pace {formatPace(state.paceZones.estimated5kPaceSecPerKm, state.settings.units)}
            </span>
          </div>
          <PaceZoneGrid state={state} />
        </section>
      </div>

      <aside className="right-rail">
        <OptimizerPanel state={state} />
        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Recent runs</p>
              <h3>History</h3>
            </div>
          </div>
          <RunList runs={state.runs.slice(0, 5)} units={state.settings.units} onOpenRun={onOpenRun} />
        </section>
      </aside>
    </section>
  );
}

function MetricCard({
  icon: Icon,
  label,
  value,
  detail,
}: {
  icon: typeof Activity;
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <article className="metric-card">
      <div className="metric-icon">
        <Icon size={18} />
      </div>
      <p>{label}</p>
      <strong>{value}</strong>
      <span>{detail}</span>
    </article>
  );
}

function PaceZoneGrid({ state }: { state: AppState }) {
  const zones: Array<[string, PaceZone]> = [
    ["Recovery", state.paceZones.recovery],
    ["Easy", state.paceZones.easy],
    ["Steady", state.paceZones.steady],
    ["Tempo", state.paceZones.tempo],
    ["5K", state.paceZones.fiveK],
    ["Intervals", state.paceZones.interval],
    ["Short reps", state.paceZones.shortRep],
  ];

  return (
    <div className="zone-grid">
      {zones.map(([label, zone]) => (
        <article key={label} className="zone-row">
          <span>{label}</span>
          <strong>{formatZone(zone.fastSecPerKm, zone.slowSecPerKm, state.settings.units)}</strong>
        </article>
      ))}
    </div>
  );
}

function WorkoutScreen({
  state,
  selectedWorkoutId,
  backLabel,
  onSelectWorkout,
  onBackToList,
  onMarkWorkout,
}: {
  state: AppState;
  selectedWorkoutId: string | null;
  backLabel: string;
  onSelectWorkout: (workoutId: string) => void;
  onBackToList: () => void;
  onMarkWorkout: (workout: Workout, status: "completed" | "skipped", outcome: string) => void;
}) {
  const workouts = useMemo(() => upcomingWorkouts(state), [state]);
  const selectedWorkout = selectedWorkoutId
    ? workouts.find((workout) => workout.id === selectedWorkoutId) ?? findWorkout(state, selectedWorkoutId)
    : null;

  if (selectedWorkout) {
    return (
      <WorkoutDetailScreen
        state={state}
        workout={selectedWorkout}
        backLabel={backLabel}
        onBack={onBackToList}
        onMarkWorkout={onMarkWorkout}
      />
    );
  }

  return (
    <section className="screen upcoming-layout">
      <div className="content-column">
        <section className="panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Plan</p>
              <h3>Upcoming workouts</h3>
            </div>
            <span className="status-chip">
              <CalendarDays size={15} />
              {workouts.length} planned
            </span>
          </div>
          <div className="upcoming-list">
            {workouts.length ? (
              workouts.map((workout) => (
                <button
                  key={workout.id}
                  className={`upcoming-workout-card ${workout.date === state.today ? "today" : ""}`}
                  type="button"
                  onClick={() => onSelectWorkout(workout.id)}
                >
                  <div className="upcoming-date">
                    <strong>{workoutDateLabel(workout, state.today)}</strong>
                    <span>{formatDate(workout.date)}</span>
                  </div>
                  <div className="upcoming-summary">
                    <strong>{workout.title}</strong>
                    <span>{workout.reason}</span>
                    {workoutEstimatedDistanceLabel(workout, state.settings.units) ? (
                      <small>Expected {workoutEstimatedDistanceLabel(workout, state.settings.units)}</small>
                    ) : null}
                    {workout.paceBasisLabel ? <small>{workout.paceBasisLabel}</small> : null}
                    {workout.trainingLoadEstimate ? (
                      <small>Load {Math.round(workout.trainingLoadEstimate)}</small>
                    ) : null}
                  </div>
                  <div className="upcoming-action">
                    <WorkoutStatus workout={workout} />
                    <ChevronRight size={17} />
                  </div>
                </button>
              ))
            ) : (
              <p className="muted-paragraph">No upcoming workouts planned.</p>
            )}
          </div>
        </section>
      </div>
      <aside className="right-rail">
        <FitnessBasisPanel state={state} />
        <OptimizerPanel state={state} />
      </aside>
    </section>
  );
}

function WorkoutDetailScreen({
  state,
  workout,
  backLabel,
  onBack,
  onMarkWorkout,
}: {
  state: AppState;
  workout: Workout;
  backLabel: string;
  onBack: () => void;
  onMarkWorkout: (workout: Workout, status: "completed" | "skipped", outcome: string) => void;
}) {
  const canMarkWorkout = workout.date <= state.today;

  return (
    <section className="screen workout-layout">
      <div className="content-column">
        <section className="panel workout-main">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">{workoutDateLabel(workout, state.today)}</p>
              <h3>{workout.title}</h3>
            </div>
            <WorkoutStatus workout={workout} />
          </div>
          <button className="secondary-button detail-back-button" type="button" onClick={onBack}>
            <ArrowLeft size={16} />
            {backLabel}
          </button>
          <p className="reason-text">{workout.reason}</p>
          {workoutEstimatedDistanceLabel(workout, state.settings.units) ? (
            <div className="optimizer-note-row">
              <span>Expected {workoutEstimatedDistanceLabel(workout, state.settings.units)}</span>
            </div>
          ) : null}
          {workout.optimizerNotes?.length || workout.trainingLoadEstimate ? (
            <div className="optimizer-note-row">
              {workout.trainingLoadEstimate ? <span>Load {Math.round(workout.trainingLoadEstimate)}</span> : null}
              {workout.optimizerScore ? <span>Plan score {Math.round(workout.optimizerScore)}</span> : null}
              {workout.optimizerNotes?.map((note) => (
                <span key={note}>{note}</span>
              ))}
            </div>
          ) : null}
          <SegmentList segments={workout.segments} units={state.settings.units} large />
          {canMarkWorkout ? (
            <div className="completion-row">
              <button
                className="secondary-button"
                type="button"
                onClick={() => onMarkWorkout(workout, "completed", "hit targets")}
              >
                <CheckCircle2 size={16} />
                Hit targets
              </button>
              <button
                className="secondary-button"
                type="button"
                onClick={() => onMarkWorkout(workout, "completed", "completed but hard")}
              >
                <Activity size={16} />
                Completed hard
              </button>
              <button
                className="secondary-button"
                type="button"
                onClick={() => onMarkWorkout(workout, "skipped", "skipped")}
              >
                <AlertTriangle size={16} />
                Skipped
              </button>
            </div>
          ) : null}
        </section>

        <section className="panel watch-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Manual Apple Watch setup</p>
              <h3>Custom workout steps</h3>
            </div>
            <Watch size={19} />
          </div>
          <ol className="watch-steps">
            {workout.watchSteps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </section>
      </div>
      <aside className="right-rail">
        <FitnessBasisPanel state={state} />
        <OptimizerPanel state={state} />
      </aside>
    </section>
  );
}

function analysisNumber(run: Run, key: string): number | null {
  const value = run.analysis?.[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function analysisNumberArray(run: Run, key: string): number[] {
  const value = run.analysis?.[key];
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item): item is number => typeof item === "number" && Number.isFinite(item));
}

function formatOptionalNumber(value: number | null, suffix = ""): string {
  if (value === null) {
    return "-";
  }
  return `${Math.round(value)}${suffix}`;
}

function formatOptionalPercent(value: number | null): string {
  if (value === null) {
    return "-";
  }
  const rounded = Math.round(value * 100);
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

function sourceLabel(source: string): string {
  return source.replace(/_/g, " ");
}

function RunDetailScreen({
  state,
  run,
  onBack,
}: {
  state: AppState;
  run: Run | null;
  onBack: () => void;
}) {
  if (!run) {
    return (
      <section className="screen">
        <section className="panel">
          <button className="secondary-button detail-back-button" type="button" onClick={onBack}>
            <ArrowLeft size={16} />
            Back
          </button>
          <p className="muted-paragraph">Run not found.</p>
        </section>
      </section>
    );
  }

  const splitPaces = analysisNumberArray(run, "splitPacesSecPerKm");
  const routeDistanceKm = analysisNumber(run, "routeDistanceKm");
  const routeDurationSec = analysisNumber(run, "routeDurationSec");
  const routeGapSec = analysisNumber(run, "routeGapSec");
  const routePointCount = analysisNumber(run, "routePointCount");
  const elevationGainM = analysisNumber(run, "elevationGainM");
  const elevationGainPerKm = analysisNumber(run, "elevationGainPerKm");
  const fadePct = analysisNumber(run, "fadePct");
  const splitPaceCv = analysisNumber(run, "splitPaceCv");
  const speedCv = analysisNumber(run, "speedCv");
  const hrDriftPct = analysisNumber(run, "hrDriftPct");
  const firstHalfHr = analysisNumber(run, "firstHalfHr");
  const secondHalfHr = analysisNumber(run, "secondHalfHr");
  const hrSampleCount = analysisNumber(run, "hrSampleCount");
  const pauseCount = analysisNumber(run, "pauseCount");
  const segmentCount = analysisNumber(run, "segmentCount");

  return (
    <section className="screen run-detail-layout">
      <div className="content-column">
        <section className="panel run-main">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">{formatDate(run.date)}</p>
              <h3>{formatDistance(run.distanceKm, state.settings.units)} run</h3>
            </div>
            <span className="status-chip">
              <Activity size={15} />
              {sourceLabel(run.source)}
            </span>
          </div>
          <button className="secondary-button detail-back-button" type="button" onClick={onBack}>
            <ArrowLeft size={16} />
            Back
          </button>
        </section>

        <section className="metric-grid">
          <MetricCard
            icon={Activity}
            label="Distance"
            value={formatDistance(run.distanceKm, state.settings.units)}
            detail={routeDistanceKm ? `Route ${formatDistance(routeDistanceKm, state.settings.units)}` : "Logged"}
          />
          <MetricCard
            icon={Clock3}
            label="Duration"
            value={formatRaceTime(run.durationSec)}
            detail={routeDurationSec ? `Route ${formatRaceTime(routeDurationSec)}` : "Elapsed"}
          />
          <MetricCard
            icon={Gauge}
            label="Average pace"
            value={formatPace(run.avgPaceSecPerKm, state.settings.units)}
            detail={fadePct !== null ? `${formatOptionalPercent(fadePct)} second-half fade` : "Whole run"}
          />
          <MetricCard
            icon={Activity}
            label="Heart rate"
            value={run.avgHr ? `${Math.round(run.avgHr)} bpm` : "-"}
            detail={run.maxHr ? `Max ${Math.round(run.maxHr)} bpm` : "No HR data"}
          />
        </section>

        <section className="panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Splits</p>
              <h3>Kilometer split times</h3>
            </div>
          </div>
          {splitPaces.length ? (
            <div className="split-list">
              {splitPaces.map((pace, index) => (
                <article key={`${run.id}-split-${index + 1}`} className="split-row">
                  <span>KM {index + 1}</span>
                  <strong>{formatRaceTime(pace)}</strong>
                  <small>{formatPace(pace, state.settings.units)}</small>
                </article>
              ))}
            </div>
          ) : (
            <p className="muted-paragraph">No split data found for this run.</p>
          )}
        </section>

        <section className="panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Run analysis</p>
              <h3>Signals</h3>
            </div>
          </div>
          <div className="analysis-grid">
            <article>
              <span>HR drift</span>
              <strong>{formatOptionalPercent(hrDriftPct)}</strong>
            </article>
            <article>
              <span>Split variation</span>
              <strong>{formatOptionalPercent(splitPaceCv)}</strong>
            </article>
            <article>
              <span>Speed variation</span>
              <strong>{formatOptionalPercent(speedCv)}</strong>
            </article>
            <article>
              <span>Route gap</span>
              <strong>{formatOptionalNumber(routeGapSec, " sec")}</strong>
            </article>
            <article>
              <span>Pause events</span>
              <strong>{formatOptionalNumber(pauseCount)}</strong>
            </article>
            <article>
              <span>Segments</span>
              <strong>{formatOptionalNumber(segmentCount)}</strong>
            </article>
          </div>
        </section>
      </div>

      <aside className="right-rail">
        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Heart rate</p>
              <h3>Breakdown</h3>
            </div>
          </div>
          <dl className="basis-list">
            <div>
              <dt>Average</dt>
              <dd>{run.avgHr ? `${Math.round(run.avgHr)} bpm` : "-"}</dd>
            </div>
            <div>
              <dt>Max</dt>
              <dd>{run.maxHr ? `${Math.round(run.maxHr)} bpm` : "-"}</dd>
            </div>
            <div>
              <dt>First half</dt>
              <dd>{formatOptionalNumber(firstHalfHr, " bpm")}</dd>
            </div>
            <div>
              <dt>Second half</dt>
              <dd>{formatOptionalNumber(secondHalfHr, " bpm")}</dd>
            </div>
            <div>
              <dt>Samples</dt>
              <dd>{formatOptionalNumber(hrSampleCount)}</dd>
            </div>
          </dl>
        </section>

        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Route</p>
              <h3>GPS data</h3>
            </div>
          </div>
          <dl className="basis-list">
            <div>
              <dt>Elevation</dt>
              <dd>{run.elevationM ? `${Math.round(run.elevationM)} m` : "-"}</dd>
            </div>
            <div>
              <dt>Gain</dt>
              <dd>{formatOptionalNumber(elevationGainM, " m")}</dd>
            </div>
            <div>
              <dt>Gain / km</dt>
              <dd>{formatOptionalNumber(elevationGainPerKm, " m")}</dd>
            </div>
            <div>
              <dt>Route points</dt>
              <dd>{formatOptionalNumber(routePointCount)}</dd>
            </div>
          </dl>
        </section>

        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Source</p>
              <h3>Import details</h3>
            </div>
          </div>
          <dl className="basis-list">
            <div>
              <dt>Type</dt>
              <dd>{run.workoutType ?? sourceLabel(run.source)}</dd>
            </div>
            <div>
              <dt>Route file</dt>
              <dd>{run.routeFile ? "Available" : "-"}</dd>
            </div>
            <div>
              <dt>Notes</dt>
              <dd>{run.notes ?? "-"}</dd>
            </div>
          </dl>
        </section>
      </aside>
    </section>
  );
}

function OptimizerPanel({ state }: { state: AppState }) {
  const training = state.trainingStatus;
  if (!training) {
    return null;
  }

  return (
    <section className="panel compact-panel optimizer-panel">
      <div className="section-heading">
        <div>
          <p className="eyeless-label">Optimizer</p>
          <h3>Training load</h3>
        </div>
      </div>
      <dl className="basis-list">
        <div>
          <dt>Fitness</dt>
          <dd>{Math.round(training.fitnessLoad)}</dd>
        </div>
        <div>
          <dt>Fatigue</dt>
          <dd>{Math.round(training.fatigueLoad)}</dd>
        </div>
        <div>
          <dt>Freshness</dt>
          <dd>{training.freshnessLabel}</dd>
        </div>
        <div>
          <dt>This week</dt>
          <dd>
            {Math.round(training.currentWeekLoad)}/{Math.round(training.targetWeekLoad)}
          </dd>
        </div>
      </dl>
      {training.signals.length ? (
        <ul className="signal-list">
          {training.signals.map((signal) => (
            <li key={signal}>{signal}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function FitnessBasisPanel({ state }: { state: AppState }) {
  return (
    <section className="panel compact-panel">
      <div className="section-heading">
        <div>
          <p className="eyeless-label">Why these paces</p>
          <h3>Fitness basis</h3>
        </div>
      </div>
      <dl className="basis-list">
        <div>
          <dt>Estimate</dt>
          <dd>{formatRaceTime(state.currentEstimate.estimated5kSec)}</dd>
        </div>
        <div>
          <dt>Method</dt>
          <dd>{state.currentEstimate.method}</dd>
        </div>
        <div>
          <dt>Confidence</dt>
          <dd>{Math.round(state.currentEstimate.confidence * 100)}%</dd>
        </div>
      </dl>
      {state.currentEstimate.signals?.length ? (
        <ul className="signal-list">
          {state.currentEstimate.signals.map((signal) => (
            <li key={signal}>{signal}</li>
          ))}
        </ul>
      ) : null}
      {state.currentEstimate.candidates.length ? (
        <div className="candidate-stack">
          {state.currentEstimate.candidates.slice(0, 3).map((candidate) => (
            <article key={candidate.runId} className="candidate-card">
              <div className="candidate-head">
                <div>
                  <strong>{formatDistance(candidate.distanceKm, state.settings.units)}</strong>
                  <span>{formatDate(candidate.date)}</span>
                </div>
                <p>{formatRaceTime(candidate.estimated5kSec)}</p>
              </div>
              <div className="candidate-meta">
                <span>{candidate.method}</span>
                <span>{Math.round(candidate.confidence * 100)}% confidence</span>
              </div>
              {candidate.evidence?.length ? (
                <ul className="signal-list compact">
                  {candidate.evidence.slice(0, 4).map((signal) => (
                    <li key={signal}>{signal}</li>
                  ))}
                </ul>
              ) : null}
            </article>
          ))}
        </div>
      ) : null}
    </section>
  );
}

function WorkoutStatus({ workout }: { workout: Workout }) {
  if (workout.status === "completed") {
    return (
      <span className="status-pill success">
        <CheckCircle2 size={14} />
        Completed
      </span>
    );
  }
  if (workout.status === "skipped") {
    return (
      <span className="status-pill warning">
        <AlertTriangle size={14} />
        Skipped
      </span>
    );
  }
  return (
    <span className="status-pill">
      <Clock3 size={14} />
      Planned
    </span>
  );
}

function formatSegmentDuration(durationMin: number): string {
  if (Number.isInteger(durationMin)) {
    return `${durationMin} min`;
  }
  const totalSeconds = Math.round(durationMin * 60);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

function segmentDistanceRange(segment: WorkoutSegment): { minKm: number; maxKm: number } | null {
  if (
    typeof segment.estimatedDistanceMinKm === "number" &&
    typeof segment.estimatedDistanceMaxKm === "number"
  ) {
    return {
      minKm: segment.estimatedDistanceMinKm,
      maxKm: segment.estimatedDistanceMaxKm,
    };
  }
  if (typeof segment.distanceKm === "number") {
    const repeatCount = segment.repeatCount ?? 1;
    const totalKm = segment.distanceKm * repeatCount;
    return { minKm: totalKm, maxKm: totalKm };
  }
  return null;
}

function formatDistanceRange(minKm: number, maxKm: number, units: Settings["units"]): string {
  if (Math.abs(maxKm - minKm) < 0.05) {
    return formatDistance((minKm + maxKm) / 2, units);
  }
  return `${formatDistance(minKm, units)}-${formatDistance(maxKm, units)}`;
}

function segmentEstimatedDistanceLabel(segment: WorkoutSegment, units: Settings["units"]): string | null {
  const range = segmentDistanceRange(segment);
  if (!range) {
    return null;
  }
  const suffix = segment.repeatCount && segment.repeatCount > 1 ? " total" : "";
  return `Est. ${formatDistanceRange(range.minKm, range.maxKm, units)}${suffix}`;
}

function workoutEstimatedDistanceLabel(workout: Workout, units: Settings["units"]): string | null {
  const ranges = workout.segments.map(segmentDistanceRange).filter((range): range is { minKm: number; maxKm: number } => Boolean(range));
  if (!ranges.length) {
    return null;
  }
  const minKm = ranges.reduce((total, range) => total + range.minKm, 0);
  const maxKm = ranges.reduce((total, range) => total + range.maxKm, 0);
  return formatDistanceRange(minKm, maxKm, units);
}

function segmentStructureLabel(segment: WorkoutSegment, units: Settings["units"]): string | null {
  const pieces: string[] = [];
  if (segment.durationMin) {
    pieces.push(formatSegmentDuration(segment.durationMin));
  }
  if (segment.distanceKm) {
    pieces.push(formatDistance(segment.distanceKm, units));
  }
  if (segment.repeatCount && segment.repeatCount > 1) {
    pieces.push(`x ${segment.repeatCount}`);
  }
  return pieces.length ? pieces.join(" ") : null;
}

function SegmentList({
  segments,
  units,
  large = false,
}: {
  segments: WorkoutSegment[];
  units: Settings["units"];
  large?: boolean;
}) {
  return (
    <div className={`segment-list ${large ? "large" : ""}`}>
      {segments.map((segment) => (
        <article key={`${segment.label}-${segment.target}`} className="segment-row">
          <div>
            <strong>{segment.label}</strong>
            <span>
              {segmentStructureLabel(segment, units)}
              {segmentStructureLabel(segment, units) && segmentEstimatedDistanceLabel(segment, units) ? " / " : null}
              {segmentEstimatedDistanceLabel(segment, units)}
            </span>
          </div>
          <p>{segment.target}</p>
        </article>
      ))}
    </div>
  );
}

const weekdayLabels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function dateFromISO(value: string): Date {
  const [year, month, day] = value.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function toISODate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function addDays(date: Date, days: number): Date {
  const next = new Date(date);
  next.setDate(next.getDate() + days);
  return next;
}

function addMonths(date: Date, months: number): Date {
  return new Date(date.getFullYear(), date.getMonth() + months, 1);
}

function calendarCells(monthDate: Date): Date[] {
  const firstOfMonth = new Date(monthDate.getFullYear(), monthDate.getMonth(), 1);
  const mondayOffset = (firstOfMonth.getDay() + 6) % 7;
  const firstCell = addDays(firstOfMonth, -mondayOffset);
  return Array.from({ length: 42 }, (_, index) => addDays(firstCell, index));
}

function monthTitle(date: Date): string {
  return date.toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

function sameMonth(left: Date, right: Date): boolean {
  return left.getFullYear() === right.getFullYear() && left.getMonth() === right.getMonth();
}

function primaryWorkoutText(workout: Workout): string {
  if (workout.type === "rest") {
    return "Rest";
  }
  return workout.title.replace("5K", "5k");
}

function CalendarScreen({
  state,
  onOpenWorkout,
  onOpenRun,
}: {
  state: AppState;
  onOpenWorkout: (workout: Workout) => void;
  onOpenRun: (run: Run) => void;
}) {
  const todayDate = dateFromISO(state.today);
  const calendarRuns = state.calendarRuns ?? state.runs;
  const plannedWorkouts = state.plannedWorkouts ?? [state.todayWorkout];
  const [visibleMonth, setVisibleMonth] = useState(
    () => new Date(todayDate.getFullYear(), todayDate.getMonth(), 1),
  );
  const [selectedDate, setSelectedDate] = useState(state.today);

  const runsByDate = useMemo(() => {
    const grouped = new Map<string, Run[]>();
    for (const run of calendarRuns) {
      const existing = grouped.get(run.date) ?? [];
      existing.push(run);
      grouped.set(run.date, existing);
    }
    return grouped;
  }, [calendarRuns]);

  const workoutsByDate = useMemo(() => {
    const grouped = new Map<string, Workout[]>();
    for (const workout of plannedWorkouts) {
      const existing = grouped.get(workout.date) ?? [];
      existing.push(workout);
      grouped.set(workout.date, existing);
    }
    return grouped;
  }, [plannedWorkouts]);

  const cells = calendarCells(visibleMonth);
  const selectedRuns = runsByDate.get(selectedDate) ?? [];
  const selectedWorkouts = workoutsByDate.get(selectedDate) ?? [];
  const monthRuns = calendarRuns.filter((run) => sameMonth(dateFromISO(run.date), visibleMonth));
  const monthWorkoutTotal = plannedWorkouts.filter((workout) =>
    sameMonth(dateFromISO(workout.date), visibleMonth),
  ).length;
  const monthRunTotal = monthRuns.reduce((total, run) => total + run.distanceKm, 0);

  return (
    <section className="screen calendar-layout">
      <section className="panel calendar-panel">
        <div className="section-heading calendar-heading">
          <div>
            <p className="eyeless-label">Training calendar</p>
            <h3>{monthTitle(visibleMonth)}</h3>
          </div>
          <div className="calendar-actions">
            <button
              className="secondary-button"
              type="button"
              onClick={() => setVisibleMonth(addMonths(visibleMonth, -1))}
            >
              Previous
            </button>
            <button
              className="secondary-button"
              type="button"
              onClick={() => {
                setVisibleMonth(new Date(todayDate.getFullYear(), todayDate.getMonth(), 1));
                setSelectedDate(state.today);
              }}
            >
              Today
            </button>
            <button
              className="secondary-button"
              type="button"
              onClick={() => setVisibleMonth(addMonths(visibleMonth, 1))}
            >
              Next
            </button>
          </div>
        </div>

        <div className="calendar-weekdays">
          {weekdayLabels.map((label) => (
            <span key={label}>{label}</span>
          ))}
        </div>
        <div className="calendar-grid">
          {cells.map((cell) => {
            const isoDate = toISODate(cell);
            const dayRuns = runsByDate.get(isoDate) ?? [];
            const dayWorkouts = workoutsByDate.get(isoDate) ?? [];
            const isToday = isoDate === state.today;
            const isSelected = isoDate === selectedDate;
            const isOutsideMonth = !sameMonth(cell, visibleMonth);
            const visibleEventCount = dayWorkouts.slice(0, 2).length + dayRuns.slice(0, 2).length;
            const hiddenEventCount = dayWorkouts.length + dayRuns.length - visibleEventCount;

            return (
              <button
                key={isoDate}
                className={`calendar-day ${isToday ? "today" : ""} ${isSelected ? "selected" : ""} ${
                  isOutsideMonth ? "outside-month" : ""
                }`}
                type="button"
                onClick={() => setSelectedDate(isoDate)}
              >
                <span className="calendar-date-number">{cell.getDate()}</span>
                <div className="calendar-events">
                  {dayWorkouts.slice(0, 2).map((workout) => (
                    <span key={workout.id} className={`calendar-event workout ${workout.status}`}>
                      {primaryWorkoutText(workout)}
                    </span>
                  ))}
                  {dayRuns.slice(0, 2).map((run) => (
                    <span key={run.id} className="calendar-event run">
                      {formatDistance(run.distanceKm, state.settings.units)}
                    </span>
                  ))}
                  {hiddenEventCount > 0 ? <span className="calendar-more">+{hiddenEventCount}</span> : null}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      <aside className="calendar-side">
        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Selected date</p>
              <h3>{formatDate(selectedDate)}</h3>
            </div>
            <CalendarDays size={19} />
          </div>
          <div className="calendar-detail-list">
            {selectedWorkouts.length ? (
              selectedWorkouts.map((workout) => (
                <button
                  key={workout.id}
                  className="calendar-detail-item"
                  type="button"
                  onClick={() => onOpenWorkout(workout)}
                >
                  <div>
                    <strong>{workout.title}</strong>
                    <span>{workout.reason}</span>
                    {workout.paceBasisLabel ? <span>{workout.paceBasisLabel}</span> : null}
                  </div>
                  <div className="calendar-detail-action">
                    <WorkoutStatus workout={workout} />
                    <ChevronRight size={16} />
                  </div>
                </button>
              ))
            ) : (
              <p className="muted-paragraph">No planned workout.</p>
            )}
            {selectedRuns.map((run) => (
              <button
                key={run.id}
                className="calendar-detail-item run-detail"
                type="button"
                onClick={() => onOpenRun(run)}
              >
                <div>
                  <strong>{formatDistance(run.distanceKm, state.settings.units)} run</strong>
                  <span>
                    {formatRaceTime(run.durationSec)} at {formatPace(run.avgPaceSecPerKm, state.settings.units)}
                  </span>
                </div>
                <ChevronRight size={16} />
              </button>
            ))}
          </div>
        </section>

        <section className="panel compact-panel">
          <div className="section-heading">
            <div>
              <p className="eyeless-label">Month summary</p>
              <h3>{monthTitle(visibleMonth)}</h3>
            </div>
          </div>
          <dl className="basis-list">
            <div>
              <dt>Runs</dt>
              <dd>{monthRuns.length}</dd>
            </div>
            <div>
              <dt>Distance</dt>
              <dd>{formatDistance(monthRunTotal, state.settings.units)}</dd>
            </div>
            <div>
              <dt>Planned</dt>
              <dd>{monthWorkoutTotal}</dd>
            </div>
          </dl>
        </section>
      </aside>
    </section>
  );
}

function UploadScreen({
  state,
  busy,
  uploadStatus,
  onImport,
  onUploadFile,
  onAddManualRun,
  onOpenRun,
}: {
  state: AppState;
  busy: boolean;
  uploadStatus: HealthImportStatus | null;
  onImport: (filePath: string) => Promise<void>;
  onUploadFile: (file: File) => void;
  onAddManualRun: (payload: Record<string, unknown>) => void;
  onOpenRun: (run: Run) => void;
}) {
  const [filePath, setFilePath] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [manualRun, setManualRun] = useState({
    date: state.today,
    distanceKm: "5",
    durationMin: "28",
    workoutType: "easy",
    notes: "",
  });

  function pickFile() {
    fileInputRef.current?.click();
  }

  return (
    <section className="screen upload-layout">
      <section className="panel import-panel">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Apple Health import</p>
            <h3>Upload export.zip</h3>
          </div>
          <FileUp size={20} />
        </div>
        <p className="muted-paragraph">
          Use Health app export data. The app parses running workouts from export.xml and stores results in local SQLite.
        </p>
        <div className="upload-actions">
          <button className="primary-button" disabled={busy} onClick={pickFile} type="button">
            <Upload size={16} />
            Choose file
          </button>
          <input
            ref={fileInputRef}
            className="hidden-file-input"
            type="file"
            accept=".zip,.xml,application/zip,text/xml,application/xml"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) {
                setFilePath(file.name);
                onUploadFile(file);
              }
              event.currentTarget.value = "";
            }}
          />
          <input
            value={filePath}
            onChange={(event) => setFilePath(event.target.value)}
            placeholder="Or paste a local path to export.zip"
          />
          <button
            className="secondary-button"
            disabled={!filePath || busy}
            onClick={() => void onImport(filePath)}
            type="button"
          >
            Import
          </button>
        </div>
        {uploadStatus ? <HealthImportProgressBar status={uploadStatus} /> : null}
        {state.lastAction?.type === "import_health_export" ? (
          <div className="import-report">
            <span>{state.lastAction.runningInserted ?? 0} new runs</span>
            <span>{state.lastAction.runningUpdated ?? 0} updated</span>
            <span>{state.lastAction.duplicatesSkipped ?? 0} duplicates</span>
            <span>{state.lastAction.routeFileCount ?? 0} route files detected</span>
          </div>
        ) : null}
      </section>

      <section className="panel manual-run-panel">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">No upload needed</p>
            <h3>Log a manual run</h3>
          </div>
          <Activity size={20} />
        </div>
        <div className="manual-grid">
          <label className="field">
            <span>Date</span>
            <input
              value={manualRun.date}
              onChange={(event) => setManualRun({ ...manualRun, date: event.target.value })}
              type="date"
            />
          </label>
          <label className="field">
            <span>Distance km</span>
            <input
              value={manualRun.distanceKm}
              onChange={(event) => setManualRun({ ...manualRun, distanceKm: event.target.value })}
              type="number"
              min="0"
              step="0.1"
            />
          </label>
          <label className="field">
            <span>Duration min</span>
            <input
              value={manualRun.durationMin}
              onChange={(event) => setManualRun({ ...manualRun, durationMin: event.target.value })}
              type="number"
              min="0"
              step="0.1"
            />
          </label>
          <label className="field">
            <span>Type</span>
            <select
              value={manualRun.workoutType}
              onChange={(event) => setManualRun({ ...manualRun, workoutType: event.target.value })}
            >
              <option value="easy">Easy</option>
              <option value="tempo">Tempo</option>
              <option value="intervals">Intervals</option>
              <option value="long">Long</option>
              <option value="race">Race / time trial</option>
            </select>
          </label>
        </div>
        <button
          className="primary-button"
          type="button"
          onClick={() =>
            onAddManualRun({
              ...manualRun,
              distanceKm: Number(manualRun.distanceKm),
              durationMin: Number(manualRun.durationMin),
            })
          }
        >
          <Save size={16} />
          Save run
        </button>
      </section>

      <section className="panel full-span">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Latest parsed runs</p>
            <h3>Run history</h3>
          </div>
        </div>
        <RunTable runs={state.runs} units={state.settings.units} onOpenRun={onOpenRun} />
      </section>
    </section>
  );
}

function HealthImportProgressBar({ status }: { status: HealthImportStatus }) {
  const isProcessing = status.phase === "processing";
  const isDone = status.phase === "done";
  const percent = status.percent ?? 0;
  const statusLabel = isDone
    ? "Import complete"
    : isProcessing
      ? "Processing Apple Health export"
      : `Uploading Apple Health export${status.percent === null ? "" : ` (${percent}%)`}`;

  return (
    <div className={`upload-progress-card ${isProcessing ? "processing" : ""} ${isDone ? "done" : ""}`}>
      <div className="upload-progress-heading">
        <div>
          <strong>{statusLabel}</strong>
          <span>{status.fileName}</span>
        </div>
        {isDone ? <CheckCircle2 size={18} /> : <Loader2 className={isProcessing ? "spin" : ""} size={18} />}
      </div>
      <div
        className={`upload-progress-track ${status.percent === null ? "indeterminate" : ""}`}
        role="progressbar"
        aria-label={statusLabel}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={status.percent ?? undefined}
      >
        <span style={{ width: status.percent === null ? undefined : `${percent}%` }} />
      </div>
    </div>
  );
}

function EstimateTimelineChart({ state }: { state: AppState }) {
  const [selectedDistanceKm, setSelectedDistanceKm] = useState<EstimateDistanceOption["distanceKm"]>(5);
  const selectedDistance =
    estimateDistanceOptions.find((option) => option.distanceKm === selectedDistanceKm) ?? estimateDistanceOptions[2];
  const timeline =
    state.estimateTimelines?.[String(selectedDistance.distanceKm)] ??
    (selectedDistance.distanceKm === 5 ? state.estimateTimeline ?? [] : state.estimateTimeline ?? []);
  const chart = useMemo(
    () => buildEstimateChartData(timeline, state.settings.goalTimeSec, selectedDistance),
    [timeline, state.settings.goalTimeSec, selectedDistance],
  );

  if (!chart) {
    const hasRuns = (state.calendarRuns?.length ?? state.runs.length) > 0;
    return (
      <p className="muted-paragraph">
        {hasRuns
          ? "Runs are imported, but trend data is not available from the current backend process. Restart the Python backend and refresh."
          : emptyStateLabel}
      </p>
    );
  }

  const improvementSec = chart.first.estimateSec - chart.latest.estimateSec;
  const improvementLabel =
    improvementSec > 0
      ? `${formatRaceTime(improvementSec)} faster`
      : improvementSec < 0
        ? `${formatRaceTime(Math.abs(improvementSec))} slower`
        : "No change";

  return (
    <div className="estimate-chart">
      <div className="estimate-chart-controls">
        <span>Estimate distance</span>
        <div className="segmented-control" role="group" aria-label="Estimate distance">
          {estimateDistanceOptions.map((option) => (
            <button
              key={option.label}
              className={option.distanceKm === selectedDistance.distanceKm ? "active" : ""}
              type="button"
              onClick={() => setSelectedDistanceKm(option.distanceKm)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
      <div className="estimate-chart-summary">
        <article>
          <span>Current {selectedDistance.label}</span>
          <strong>{formatRaceTime(chart.latest.estimateSec)}</strong>
        </article>
        <article>
          <span>Change</span>
          <strong>{improvementLabel}</strong>
        </article>
        <article>
          <span>Goal equivalent</span>
          <strong>{formatRaceTime(chart.goalSec)}</strong>
        </article>
      </div>
      <div className="estimate-chart-frame" role="img" aria-label={`${selectedDistance.label} estimate over time`}>
        <ResponsiveContainer width="100%" height={300}>
          <LineChart data={chart.data} margin={{ top: 18, right: 22, bottom: 12, left: 12 }}>
            <CartesianGrid stroke="#e3eaf1" vertical={false} />
            <XAxis
              dataKey="dateMs"
              type="number"
              domain={["dataMin", "dataMax"]}
              minTickGap={34}
              tick={{ fill: "#63758a", fontSize: 11, fontWeight: 700 }}
              tickFormatter={(value) => formatDate(toISODate(new Date(Number(value))))}
              tickLine={false}
            />
            <YAxis
              domain={[chart.minValue, chart.maxValue]}
              tick={{ fill: "#63758a", fontSize: 11, fontWeight: 700 }}
              tickFormatter={(value) => formatRaceTime(Number(value))}
              tickLine={false}
              width={58}
            />
            <Tooltip
              content={(props) => <EstimateChartTooltip {...props} />}
              cursor={{ stroke: "#9fb0c3", strokeDasharray: "4 4" }}
            />
            <ReferenceLine
              y={chart.goalSec}
              stroke="#10845f"
              strokeDasharray="6 6"
              ifOverflow="extendDomain"
              label={{ value: "Goal", position: "right", fill: "#10845f", fontSize: 12, fontWeight: 800 }}
            />
            <Line
              type="monotone"
              dataKey="estimateSec"
              name={`${selectedDistance.label} estimate`}
              stroke="#2f68e8"
              strokeWidth={3}
              dot={{ r: 3.5, strokeWidth: 2, fill: "#ffffff", stroke: "#2f68e8" }}
              activeDot={{ r: 6, strokeWidth: 2, fill: "#2f68e8", stroke: "#ffffff" }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

type EstimateChartDataPoint = EstimateTimelinePoint & {
  confidencePercent: number;
  dateMs: number;
  dateLabel: string;
  distanceLabel: string;
  estimateSec: number;
  estimateLabel: string;
  sourceSummary: string;
};

function EstimateChartTooltip({ active, payload }: TooltipContentProps<TooltipValueType, string | number>) {
  if (!active || !payload?.length) {
    return null;
  }

  const point = payload[0]?.payload as EstimateChartDataPoint | undefined;
  if (!point) {
    return null;
  }

  return (
    <div className="estimate-chart-tooltip">
      <span>{point.dateLabel}</span>
      <strong>{point.estimateLabel}</strong>
      <small>{point.distanceLabel} estimate</small>
      <small>{point.method}</small>
      <small>{point.confidencePercent}% confidence</small>
      <small>{point.sourceSummary}</small>
    </div>
  );
}

function projectRaceTime(sourceSec: number, sourceKm: number, targetKm: number): number {
  return Math.round(sourceSec * Math.pow(targetKm / sourceKm, 1.06));
}

function buildEstimateChartData(
  points: EstimateTimelinePoint[],
  goalTimeSec: number,
  selectedDistance: EstimateDistanceOption,
) {
  const sorted = [...points].sort((left, right) => left.date.localeCompare(right.date));
  if (sorted.length < 2) {
    return null;
  }

  const goalSec = projectRaceTime(goalTimeSec, 5, selectedDistance.distanceKm);
  const projected = sorted.map((point) => ({
    ...point,
    estimateSec: point.estimatedSec ?? projectRaceTime(point.estimated5kSec, 5, selectedDistance.distanceKm),
  }));
  const values = [...projected.map((point) => point.estimateSec), goalSec];
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const span = Math.max(selectedDistance.distanceKm === 1 ? 20 : 60, rawMax - rawMin);
  const tickStep = selectedDistance.distanceKm === 1 ? 10 : 30;
  const minValue = Math.max(0, Math.floor((rawMin - span * 0.18) / tickStep) * tickStep);
  const maxValue = Math.ceil((rawMax + span * 0.18) / tickStep) * tickStep;
  const data: EstimateChartDataPoint[] = projected.map((point) => ({
    ...point,
    confidencePercent: Math.round(point.confidence * 100),
    dateMs: dateFromISO(point.date).getTime(),
    dateLabel: formatDate(point.date),
    distanceLabel: selectedDistance.label,
    estimateLabel: formatRaceTime(point.estimateSec),
    sourceSummary: point.sourceDistanceKm
      ? `${point.sourceDate === point.date ? "Source" : "Best evidence through this date"}: ${point.sourceDistanceKm.toFixed(
          1,
        )} km on ${formatDate(point.sourceDate ?? point.date)}`
      : point.method,
  }));

  return {
    data,
    first: data[0],
    latest: data[data.length - 1],
    goalSec,
    minValue,
    maxValue,
  };
}

function ProgressScreen({ state }: { state: AppState }) {
  const trend = [...state.fitnessHistory].reverse();

  return (
    <section className="screen progress-layout">
      <section className="panel full-span">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Fitness estimate</p>
            <h3>Fitness estimate trend</h3>
          </div>
          <LineChartIcon size={20} />
        </div>
        <EstimateTimelineChart state={state} />
      </section>

      <section className="panel">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Latest estimate records</p>
            <h3>Recompute history</h3>
          </div>
        </div>
        <div className="trend-strip">
          {trend.length ? (
            trend.map((point) => (
              <article key={point.date} className="trend-point">
                <span>{formatDate(point.date)}</span>
                <strong>{formatRaceTime(point.estimated5kSec)}</strong>
                <small>{point.method}</small>
              </article>
            ))
          ) : (
            <p className="muted-paragraph">{emptyStateLabel}</p>
          )}
        </div>
      </section>

      <section className="panel">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Best efforts</p>
            <h3>Projected marks</h3>
          </div>
          <Target size={20} />
        </div>
        <div className="effort-grid">
          {state.bestEfforts.length ? (
            state.bestEfforts.map((effort) => (
              <article key={effort.label} className="effort-card">
                <span>{effort.label}</span>
                <strong>{formatRaceTime(effort.projectedSec)}</strong>
                <small>
                  From {formatDistance(effort.sourceDistanceKm, state.settings.units)} on{" "}
                  {formatDate(effort.sourceDate)}
                </small>
              </article>
            ))
          ) : (
            <p className="muted-paragraph">{emptyStateLabel}</p>
          )}
        </div>
      </section>

      <section className="panel full-span">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Training log</p>
            <h3>Recent runs</h3>
          </div>
        </div>
        <RunTable runs={state.runs} units={state.settings.units} />
      </section>
    </section>
  );
}

function SettingsScreen({
  state,
  busy,
  onSave,
  onDeleteData,
}: {
  state: AppState;
  busy: boolean;
  onSave: (settings: Partial<Settings>) => void;
  onDeleteData: () => Promise<void>;
}) {
  const [deleteConfirm, setDeleteConfirm] = useState("");
  const [draft, setDraft] = useState({
    ...state.settings,
    runDays: state.settings.runDays ?? defaultRunDays,
    goalTime: formatRaceTime(state.settings.goalTimeSec),
    current5k: formatRaceTime(state.settings.current5kSec),
  });
  const canDeleteData = deleteConfirm.trim() === "DELETE";

  useEffect(() => {
    setDraft({
      ...state.settings,
      runDays: state.settings.runDays ?? defaultRunDays,
      goalTime: formatRaceTime(state.settings.goalTimeSec),
      current5k: formatRaceTime(state.settings.current5kSec),
    });
  }, [state.settings]);

  function toggleRunDay(day: string) {
    const isSelected = draft.runDays.includes(day);
    const nextRunDays = isSelected
      ? draft.runDays.filter((selectedDay) => selectedDay !== day)
      : weekdayOptions.filter((option) => [...draft.runDays, day].includes(option));
    setDraft({ ...draft, runDays: nextRunDays });
  }

  return (
    <section className="screen settings-layout">
      <section className="panel settings-panel">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Training defaults</p>
            <h3>Goal and schedule</h3>
          </div>
          <SettingsIcon size={20} />
        </div>
        <div className="settings-grid">
          <label className="field">
            <span>Goal 5K time</span>
            <input
              value={draft.goalTime}
              onChange={(event) => setDraft({ ...draft, goalTime: event.target.value })}
              placeholder="25:00"
            />
          </label>
          <label className="field">
            <span>Goal date</span>
            <input
              value={draft.goalDate}
              onChange={(event) => setDraft({ ...draft, goalDate: event.target.value })}
              type="date"
            />
          </label>
          <label className="field">
            <span>Manual current 5K</span>
            <input
              value={draft.current5k}
              onChange={(event) => setDraft({ ...draft, current5k: event.target.value })}
              placeholder="28:00"
            />
          </label>
          <label className="field">
            <span>Units</span>
            <select
              value={draft.units}
              onChange={(event) => setDraft({ ...draft, units: event.target.value as Settings["units"] })}
            >
              <option value="metric">Metric</option>
              <option value="imperial">Imperial</option>
            </select>
          </label>
          <fieldset className="day-picker">
            <legend>Run days</legend>
            <div className="day-picker-grid">
              {weekdayOptions.map((day) => (
                <button
                  key={day}
                  className={`day-toggle ${draft.runDays.includes(day) ? "selected" : ""}`}
                  type="button"
                  onClick={() => toggleRunDay(day)}
                >
                  {day.slice(0, 3)}
                </button>
              ))}
            </div>
            <p>{draft.runDays.length} runs per week</p>
          </fieldset>
        </div>
        <button
          className="primary-button"
          disabled={busy || draft.runDays.length === 0}
          type="button"
          onClick={() =>
            onSave({
              goalTimeSec: parseRaceTime(draft.goalTime),
              goalDate: draft.goalDate,
              current5kSec: parseRaceTime(draft.current5k),
              runDays: draft.runDays,
              units: draft.units,
            })
          }
        >
          <Save size={16} />
          Save settings
        </button>
      </section>
      <section className="panel danger-zone">
        <div className="section-heading">
          <div>
            <p className="eyeless-label">Danger zone</p>
            <h3>Delete local data</h3>
          </div>
          <Trash2 size={20} />
        </div>
        <p className="muted-paragraph">
          This removes imported runs, manual runs, workout history, fitness estimates, uploaded import files,
          and resets settings to defaults.
        </p>
        {state.lastAction?.type === "delete_all_data" ? (
          <div className="delete-report">
            <span>Data cleared</span>
            <span>{state.lastAction.importFilesDeleted ?? 0} import files removed</span>
          </div>
        ) : null}
        <label className="field delete-confirm-field">
          <span>Type DELETE to confirm</span>
          <input
            value={deleteConfirm}
            onChange={(event) => setDeleteConfirm(event.target.value)}
            placeholder="DELETE"
          />
        </label>
        <button
          className="danger-button"
          disabled={busy || !canDeleteData}
          type="button"
          onClick={() => {
            setDeleteConfirm("");
            void onDeleteData();
          }}
        >
          <Trash2 size={16} />
          Delete all data
        </button>
      </section>
    </section>
  );
}

function RunList({
  runs,
  units,
  onOpenRun,
}: {
  runs: Run[];
  units: Settings["units"];
  onOpenRun?: (run: Run) => void;
}) {
  if (!runs.length) {
    return <p className="muted-paragraph">{emptyStateLabel}</p>;
  }

  return (
    <div className="run-list">
      {runs.map((run) => (
        <button
          key={run.id}
          className="run-list-row"
          type="button"
          onClick={() => onOpenRun?.(run)}
          disabled={!onOpenRun}
        >
          <div>
            <strong>{formatDate(run.date)}</strong>
            <span>{formatDistance(run.distanceKm, units)}</span>
          </div>
          <p>{formatPace(run.avgPaceSecPerKm, units)}</p>
        </button>
      ))}
    </div>
  );
}

function RunTable({
  runs,
  units,
  onOpenRun,
}: {
  runs: Run[];
  units: Settings["units"];
  onOpenRun?: (run: Run) => void;
}) {
  if (!runs.length) {
    return <p className="muted-paragraph">{emptyStateLabel}</p>;
  }

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Date</th>
            <th>Distance</th>
            <th>Duration</th>
            <th>Pace</th>
            <th>Avg HR</th>
            <th>Source</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr
              key={run.id}
              className={onOpenRun ? "clickable-table-row" : undefined}
              role={onOpenRun ? "button" : undefined}
              tabIndex={onOpenRun ? 0 : undefined}
              onClick={() => onOpenRun?.(run)}
              onKeyDown={(event) => {
                if (!onOpenRun) {
                  return;
                }
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  onOpenRun(run);
                }
              }}
            >
              <td>{formatDate(run.date)}</td>
              <td>{formatDistance(run.distanceKm, units)}</td>
              <td>{formatRaceTime(run.durationSec)}</td>
              <td>{formatPace(run.avgPaceSecPerKm, units)}</td>
              <td>{run.avgHr ? Math.round(run.avgHr) : "-"}</td>
              <td>{run.source.replace("_", " ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default App;




