import type { Units } from "./types";

const KM_PER_MILE = 1.609344;

export function formatRaceTime(totalSeconds: number): string {
  const rounded = Math.round(totalSeconds);
  const minutes = Math.floor(rounded / 60);
  const seconds = rounded % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

export function formatSignedTime(totalSeconds: number): string {
  const sign = totalSeconds > 0 ? "+" : totalSeconds < 0 ? "-" : "";
  return `${sign}${formatRaceTime(Math.abs(totalSeconds))}`;
}

export function formatDistance(distanceKm: number, units: Units): string {
  if (units === "imperial") {
    return `${(distanceKm / KM_PER_MILE).toFixed(1)} mi`;
  }
  return `${distanceKm.toFixed(1)} km`;
}

export function formatPace(secPerKm: number, units: Units): string {
  const seconds = units === "imperial" ? secPerKm * KM_PER_MILE : secPerKm;
  const rounded = Math.round(seconds);
  const minutes = Math.floor(rounded / 60);
  const remainder = rounded % 60;
  return `${minutes}:${remainder.toString().padStart(2, "0")}/${units === "imperial" ? "mi" : "km"}`;
}

export function formatZone(
  fastSecPerKm: number,
  slowSecPerKm: number,
  units: Units,
): string {
  if (fastSecPerKm === slowSecPerKm) {
    return formatPace(fastSecPerKm, units);
  }
  return `${formatPace(fastSecPerKm, units)} - ${formatPace(slowSecPerKm, units)}`;
}

export function formatDate(value: string): string {
  const date = new Date(`${value}T12:00:00`);
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
  }).format(date);
}

export function parseRaceTime(value: string): number {
  const trimmed = value.trim();
  if (!trimmed) {
    return 0;
  }
  const parts = trimmed.split(":").map((part) => Number(part));
  if (parts.some((part) => Number.isNaN(part))) {
    return Number(trimmed) * 60;
  }
  if (parts.length === 1) {
    return parts[0] * 60;
  }
  return parts[0] * 60 + parts[1];
}
