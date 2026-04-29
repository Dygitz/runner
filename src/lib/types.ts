export type Units = "metric" | "imperial";

export interface Settings {
  goalTimeSec: number;
  goalDate: string;
  current5kSec: number;
  runDays?: string[];
  weeklyRunDays: number;
  maxWeeklyRuns: number;
  units: Units;
  trainingStartDate: string;
}

export interface PaceZone {
  label: string;
  fastSecPerKm: number;
  slowSecPerKm: number;
}

export interface PaceZones {
  estimated5kPaceSecPerKm: number;
  recovery: PaceZone;
  easy: PaceZone;
  steady: PaceZone;
  tempo: PaceZone;
  fiveK: PaceZone;
  interval: PaceZone;
  shortRep: PaceZone;
}

export interface WorkoutSegment {
  label: string;
  durationMin: number | null;
  distanceKm: number | null;
  repeatCount?: number | null;
  estimatedDistanceMinKm?: number | null;
  estimatedDistanceMaxKm?: number | null;
  target: string | null;
}

export interface Workout {
  id: string;
  date: string;
  type: string;
  title: string;
  reason: string;
  segments: WorkoutSegment[];
  watchSteps: string[];
  status: "planned" | "completed" | "skipped";
  outcome: string | null;
  completedAt?: string | null;
  trainingLoadEstimate?: number;
  optimizerScore?: number;
  optimizerNotes?: string[];
  paceBasis5kSec?: number;
  paceBasisLabel?: string;
}

export interface Run {
  id: string;
  source: string;
  sourceId: string | null;
  date: string;
  distanceKm: number;
  durationSec: number;
  avgPaceSecPerKm: number;
  avgHr: number | null;
  maxHr: number | null;
  elevationM: number | null;
  workoutType: string | null;
  routeFile: string | null;
  notes: string | null;
  analysis?: Record<string, unknown>;
}

export interface FitnessEstimate {
  estimated5kSec: number;
  method: string;
  sourceRunId: string | null;
  confidence: number;
  candidates: Array<{
    runId: string;
    date: string;
    distanceKm: number;
    durationSec: number;
    estimated5kSec: number;
    rawEstimated5kSec?: number;
    method: string;
    confidence: number;
    effortScore?: number;
    continuityScore?: number;
    pacingScore?: number;
    routeScore?: number;
    maxHrRatio?: number | null;
    avgHrRatio?: number | null;
    intervalLike?: boolean;
    evidence?: string[];
  }>;
  signals?: string[];
}

export interface FitnessHistoryPoint {
  date: string;
  estimated5kSec: number;
  method: string;
  confidence: number;
}

export interface EstimateTimelinePoint extends FitnessHistoryPoint {
  estimatedSec?: number;
  estimateDistanceKm?: number;
  sourceRunId: string | null;
  sourceDate?: string;
  sourceDistanceKm?: number;
}

export interface WeeklySummary {
  weekStart: string;
  runCount: number;
  distanceKm: number;
  previousDistanceKm: number;
  trainingLoad?: number;
  previousTrainingLoad?: number;
  hardWorkoutCount: number;
}

export interface WeeklyLoad {
  weekStart: string;
  load: number;
}

export interface TrainingStatus {
  fitnessLoad: number;
  fatigueLoad: number;
  freshness: number;
  freshnessLabel: string;
  currentWeekLoad: number;
  previousWeekLoad: number;
  targetWeekLoad: number;
  rampRate: number | null;
  recentQualityMix: Record<string, number>;
  weeklyLoads: WeeklyLoad[];
  signals: string[];
}

export interface BestEffort {
  label: string;
  projectedSec: number;
  sourceDistanceKm: number;
  sourceDate: string;
}

export interface LastAction {
  type: string;
  savedPath?: string;
  routeFileCount?: number;
  workoutsSeen?: number;
  runningInserted?: number;
  runningUpdated?: number;
  duplicatesSkipped?: number;
  inserted?: boolean;
  deletedTables?: string[];
  importFilesDeleted?: number;
}

export interface AppState {
  settings: Settings;
  today: string;
  daysUntilGoal: number;
  currentEstimate: FitnessEstimate;
  gapSec: number;
  paceZones: PaceZones;
  weeklySummary: WeeklySummary;
  trainingStatus?: TrainingStatus;
  todayWorkout: Workout;
  runs: Run[];
  calendarRuns?: Run[];
  plannedWorkouts?: Workout[];
  fitnessHistory: FitnessHistoryPoint[];
  estimateTimeline?: EstimateTimelinePoint[];
  estimateTimelines?: Record<string, EstimateTimelinePoint[]>;
  bestEfforts: BestEffort[];
  dbPath: string;
  lastAction?: LastAction;
}
