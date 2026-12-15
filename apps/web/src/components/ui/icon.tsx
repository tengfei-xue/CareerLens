import type { ReactNode } from "react";
import { cn } from "./lib/utils";

const PATHS: Record<string, ReactNode> = {
  overview: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </>
  ),
  plus: (
    <>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </>
  ),
  person: (
    <>
      <circle cx="12" cy="8" r="3.6" />
      <path d="M4.8 20c.9-3.6 3.7-5.4 7.2-5.4s6.3 1.8 7.2 5.4" />
    </>
  ),
  briefcase: (
    <>
      <rect x="3" y="7.5" width="18" height="12" rx="1.5" />
      <path d="M9 7.5V6a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 6v1.5" />
      <path d="M3 12.5h18" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M12 7.6V12l3 1.8" />
    </>
  ),
  folder: (
    <>
      <path d="M3.6 7.2A1.6 1.6 0 0 1 5.2 5.6h3.3l1.8 2.1h8.5a1.6 1.6 0 0 1 1.6 1.6v7.5a1.6 1.6 0 0 1-1.6 1.6H5.2a1.6 1.6 0 0 1-1.6-1.6z" />
      <path d="M3.6 10.4h16.8" />
    </>
  ),
  database: (
    <>
      <ellipse cx="12" cy="6.4" rx="7.4" ry="2.9" />
      <path d="M4.6 6.4v11.2c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9V6.4" />
      <path d="M4.6 12c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9" />
    </>
  ),
  gear: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3.4v2.2M12 18.4v2.2M4.6 12H6.8M17.2 12h2.2M6.7 6.7l1.6 1.6M15.7 15.7l1.6 1.6M17.3 6.7l-1.6 1.6M8.3 15.7l-1.6 1.6" />
    </>
  ),
  lock: (
    <>
      <rect x="4.6" y="10.4" width="14.8" height="9.2" rx="1.6" />
      <path d="M8.2 10.4V7.9a3.8 3.8 0 0 1 7.6 0v2.5" />
    </>
  ),
  search: (
    <>
      <circle cx="10.6" cy="10.6" r="6.2" />
      <path d="M15.2 15.2 20 20" />
    </>
  ),
  external: (
    <>
      <path d="M13.4 4.6H19V10" />
      <path d="M19 4.6 11.4 12.2" />
      <path d="M18.4 14.2v4.4a1.4 1.4 0 0 1-1.4 1.4H5.6a1.4 1.4 0 0 1-1.4-1.4V7a1.4 1.4 0 0 1 1.4-1.4h4.2" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M12 11v5.2" />
      <path d="M12 8.1h.01" />
    </>
  ),
  warning: (
    <>
      <path d="M12 4.4 20.4 19H3.6z" />
      <path d="M12 9.8v4.1" />
      <path d="M12 16.6h.01" />
    </>
  ),
  close: (
    <>
      <path d="M6.4 6.4 17.6 17.6" />
      <path d="M17.6 6.4 6.4 17.6" />
    </>
  ),
  check: <path d="M5 12.6 9.6 17 19 7.2" />,
  chevron: <path d="M9.5 6.5 15 12l-5.5 5.5" />,
  arrowLeft: (
    <>
      <path d="M19 12H5.4" />
      <path d="M11 5.8 5 12l6 6.2" />
    </>
  ),
  refresh: (
    <>
      <path d="M19 12a7 7 0 1 1-2.2-5.1" />
      <path d="M19.4 4.6v3.9h-3.9" />
    </>
  ),
  file: (
    <>
      <path d="M6.4 3.8h7l4.2 4.2v12.2H6.4z" />
      <path d="M13.2 3.8v4.4h4.4" />
    </>
  ),
  link: (
    <>
      <path d="M10 13.8a3.4 3.4 0 0 0 4.8 0l2.4-2.4a3.4 3.4 0 0 0-4.8-4.8l-1 1" />
      <path d="M14 10.2a3.4 3.4 0 0 0-4.8 0L6.8 12.6a3.4 3.4 0 0 0 4.8 4.8l1-1" />
    </>
  ),
  menu: (
    <>
      <path d="M4 7h16" />
      <path d="M4 12h16" />
      <path d="M4 17h16" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v10.4" />
      <path d="M7.8 10.6 12 14.8l4.2-4.2" />
      <path d="M5 19.4h14" />
    </>
  ),
  print: (
    <>
      <path d="M7 8.4V4.6h10v3.8" />
      <rect x="4.6" y="8.4" width="14.8" height="7.4" rx="1.4" />
      <path d="M7 15.8v3.6h10v-3.6" />
    </>
  ),
  shield: (
    <>
      <path d="M12 3.8 5.4 6.4v5.8c0 3.7 2.7 6.8 6.6 8 3.9-1.2 6.6-4.3 6.6-8V6.4z" />
      <path d="M9.3 12.2 11.3 14l3.6-3.9" />
    </>
  ),
  layers: (
    <>
      <path d="M12 4.6 20 8.4 12 12.2 4 8.4z" />
      <path d="M4 12.6 12 16.4 20 12.6" />
      <path d="M4 16.4 12 20.2 20 16.4" />
    </>
  ),
  target: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <circle cx="12" cy="12" r="3.6" />
    </>
  ),
};

export type IconName = keyof typeof PATHS;

export default function Icon({ name, size = 18, className }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg
      className={cn("inline-block flex-none", className)}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name] ?? null}
    </svg>
  );
}
