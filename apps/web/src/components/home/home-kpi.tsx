"use client";

import Link from "next/link";
import { Briefcase, FileCheck2, Flame, UserCheck } from "lucide-react";
import { ICON, SURFACE_CARD, SURFACE_CARD_HOVER } from "./home-surface";
import { spaceActivatesLink } from "./space-activates-link";

/* 概览条只放真实读到的数：读不到的那一项显示短横，不冒充 0。 */
export type HomeKpi = {
  profile: { filled: boolean | null; experiences: number | null };
  roles: number | null;
  reports: number | null;
  week: { count: number; minutes: number } | null;
};

function Card({
  href,
  icon,
  tone,
  label,
  value,
  meta,
}: {
  href: string;
  icon: React.ReactNode;
  tone: string;
  label: string;
  value: string;
  meta: string;
}) {
  return (
    <Link
      href={href}
      onKeyDown={spaceActivatesLink}
      className={`${SURFACE_CARD} ${SURFACE_CARD_HOVER} flex items-center gap-3 p-3.5 text-left no-underline`}
    >
      <span className={`grid size-9 shrink-0 place-items-center rounded-lg ring-1 ${tone}`}>{icon}</span>
      <span className="min-w-0">
        <span className="block text-[11.5px] text-slate-500">{label}</span>
        <span className="mt-0.5 flex items-baseline gap-1.5">
          <span className="text-[15px] font-semibold tracking-tight text-slate-900 tabular-nums">{value}</span>
          <span className="truncate text-[11px] text-slate-500 tabular-nums">{meta}</span>
        </span>
      </span>
    </Link>
  );
}

export default function HomeKpiStrip({ kpi }: { kpi: HomeKpi }) {
  const { profile, roles, reports, week } = kpi;
  return (
    <section className="grid grid-cols-2 gap-3 lg:grid-cols-4" aria-label="准备概览">
      <Card
        href="/profile"
        icon={<UserCheck className={`${ICON} text-slate-700`} />}
        tone="bg-slate-100/90 ring-slate-900/[0.05]"
        label="求职背景"
        value={profile.filled === null ? "—" : profile.filled ? "已完善" : "待完善"}
        meta={profile.experiences === null ? "状态未读取" : `${profile.experiences} 段经历`}
      />
      <Card
        href="/roles"
        icon={<Briefcase className={`${ICON} text-[#0066ff]`} />}
        tone="bg-blue-50/80 ring-blue-500/10"
        label="目标岗位"
        value={roles === null ? "—" : String(roles)}
        meta={roles === null ? "状态未读取" : "个关注中"}
      />
      <Card
        href="/results"
        icon={<FileCheck2 className={`${ICON} text-emerald-600`} />}
        tone="bg-emerald-50/80 ring-emerald-500/10"
        label="准备报告"
        value={reports === null ? "—" : String(reports)}
        meta={reports === null ? "状态未读取" : "份可读"}
      />
      <Card
        href="/preparation"
        icon={<Flame className={`${ICON} text-amber-600`} />}
        tone="bg-amber-50/80 ring-amber-500/10"
        label="本周练习"
        value={week === null ? "—" : String(week.count)}
        meta={week === null ? "状态未读取" : `项 · ${week.minutes} min`}
      />
    </section>
  );
}
