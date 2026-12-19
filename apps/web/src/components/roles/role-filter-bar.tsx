"use client";

import { useEffect, useRef, useState } from "react";
import { BookmarkPlus, Check, ChevronDown, MapPin, X } from "lucide-react";
import { cn } from "../ui/lib/utils";
import { SURFACE_CARD } from "../ui/saas-surface";
import { CITY_GROUPS, CITY_TABS, HOT_CITIES, cityTabLetters, type CityTabKey } from "../../lib/role-city-data";
import {
  ANY,
  FACET_LABELS,
  FACET_OPTIONS,
  FACET_ORDER,
  INDUSTRY_GROUPS,
  UNSUPPORTED_FACETS,
  activeFilterCount,
  facetTriggerLabel,
  type RoleFacet,
  type RoleFilters,
} from "../../lib/role-filter-data";

const TRIGGER =
  "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-slate-900/[0.08] bg-[#f8fafc] px-[11px] text-[12.5px] font-medium whitespace-nowrap text-slate-700 transition-[background,border-color,color] duration-[140ms] hover:border-slate-900/[0.18] hover:bg-white hover:text-slate-900 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-[#0066ff]/25";
const TRIGGER_OPEN = "border-[#0066ff]/45 bg-[#f0f6ff] text-[#0052cc]";
const POPOVER =
  "absolute top-[calc(100%+6px)] left-0 z-40 min-w-[156px] rounded-xl bg-white p-1.5 shadow-[0_14px_36px_rgba(15,23,42,0.13),0_0_0_1px_rgba(15,23,42,0.07)]";
const OPTION =
  "flex w-full cursor-pointer items-center justify-between gap-2.5 rounded-[7px] border-0 bg-transparent px-2.5 py-[7px] text-left text-[12.5px] whitespace-nowrap text-slate-700 transition-colors duration-[120ms] hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-[#0066ff]/25";
const OPTION_SELECTED = "bg-[#f0f6ff] font-medium text-[#0066ff]";

function OptionButton({ label, hint, selected, onSelect, wrap }: {
  label: string;
  hint?: string;
  selected: boolean;
  onSelect: () => void;
  wrap?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(OPTION, wrap && "whitespace-normal break-words", selected && OPTION_SELECTED)}
    >
      <span className="min-w-0">
        {label}
        {hint ? <span className="ml-1 text-[11px] font-normal text-slate-400">{hint}</span> : null}
      </span>
      {selected ? <Check className="size-3.5 shrink-0 text-[#0066ff]" /> : null}
    </button>
  );
}

function FacetPopover({ facet, value, onChange }: {
  facet: RoleFacet;
  value: string;
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const wrap = useRef<HTMLDivElement>(null);

  /* 面板比触发器宽：按视口夹紧水平偏移，避免面板伸出视口产生横向滚动。 */
  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    const rect = wrap.current?.getBoundingClientRect();
    const viewport = document.documentElement.clientWidth || window.innerWidth;
    /* 面板 CSS 宽度含 100vw（可能带滚动条），估算时留 48px 余量保证右缘不出视口。 */
    const width = Math.min(facet === "industry" ? 640 : facet === "exp" ? 176 : 156, viewport - 48);
    if (rect) {
      const target = Math.min(Math.max(rect.left, 16), Math.max(16, viewport - width - 16));
      setOffset(Math.round(target - rect.left));
    }
    setOpen(true);
  };

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (wrap.current && event.target instanceof Node && !wrap.current.contains(event.target)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const active = value !== ANY;
  const unsupported = UNSUPPORTED_FACETS.includes(facet);
  return (
    <div className="relative" ref={wrap}>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={toggle}
        className={cn(TRIGGER, (open || active) && TRIGGER_OPEN)}
      >
        <span>{facetTriggerLabel(facet, value)}</span>
        <ChevronDown className={cn("size-3.5 opacity-60 transition-transform duration-150", open && "rotate-180")} />
      </button>
      {open ? (
        facet === "industry" ? (
          <div
            className={cn(
              POPOVER,
              "w-[min(640px,calc(100vw-3rem))] p-3.5",
            )}
            style={{ left: offset }}
            role="menu"
            aria-label="选择公司行业"
          >
            <div className="mb-2.5 flex items-center justify-between border-b border-slate-900/[0.06] pb-2.5">
              <span className="text-[12.5px] font-semibold text-slate-900">选择公司行业</span>
              <button
                type="button"
                onClick={() => { onChange(ANY); setOpen(false); }}
                className={cn(
                  "cursor-pointer border-0 bg-transparent p-0 text-[12px] font-medium",
                  value === ANY ? "text-[#0066ff]" : "text-slate-400 hover:text-slate-700",
                )}
              >
                不限
              </button>
            </div>
            <div className="max-h-[340px] space-y-3.5 overflow-x-hidden overflow-y-auto pr-1">
              {INDUSTRY_GROUPS.map((group) => (
                <div className="grid grid-cols-1 items-start gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,3fr)]" key={group.group}>
                  <div className="pt-1.5 text-[12px] font-medium break-words text-slate-500">{group.group}</div>
                  <div className="grid grid-cols-2 gap-1 sm:grid-cols-[repeat(3,minmax(0,1fr))]">
                    {group.items.map((item) => (
                      <OptionButton
                        key={item}
                        label={item}
                        wrap
                        selected={value === item}
                        onSelect={() => { onChange(item); setOpen(false); }}
                      />
                    ))}
                  </div>
                </div>
              ))}
            </div>
            {unsupported ? <FacetNote /> : null}
          </div>
        ) : (
          <div
            className={cn(POPOVER, facet === "exp" && "min-w-[176px]")}
            style={{ left: offset }}
            role="menu"
            aria-label={FACET_LABELS[facet]}
          >
            {FACET_OPTIONS[facet].map((option) => (
              <OptionButton
                key={option}
                label={option}
                hint={facet === "exp" && option === "在校生" ? "(实习)" : undefined}
                selected={value === option}
                onSelect={() => { onChange(option); setOpen(false); }}
              />
            ))}
            {unsupported ? <FacetNote /> : null}
          </div>
        )
      ) : null}
    </div>
  );
}

/* 行业与规模在招聘来源里没有结构化字段：命中只来自 JD 原文关键词，弹层里说清楚。 */
function FacetNote() {
  return (
    <p className="m-0 mt-2 border-t border-slate-900/[0.06] px-2.5 pt-2 text-[11px] leading-normal text-slate-400">
      来源没有提供这一维的结构化字段，按 JD 原文关键词匹配。
    </p>
  );
}

export function CityModal({ open, value, onPick, onClose }: {
  open: boolean;
  value: string;
  onPick: (city: string) => void;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<CityTabKey>("hot");
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/32 p-4 backdrop-blur-[2px]"
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="请选择城市"
        className="flex max-h-[82vh] w-full max-w-[760px] flex-col overflow-hidden rounded-2xl bg-white shadow-[0_24px_60px_rgba(15,23,42,0.22)]"
      >
        <div className="flex items-center justify-between border-b border-slate-900/[0.07] px-6 py-4">
          <h2 className="m-0 text-[16px] font-semibold text-slate-900">请选择城市</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="grid size-8 cursor-pointer place-items-center rounded-lg border-0 bg-transparent text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="flex shrink-0 items-center gap-6 border-b border-slate-900/[0.07] bg-[#fafbfc] px-6" role="tablist" aria-label="城市分组">
          {CITY_TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              onClick={() => setTab(item.key)}
              className={cn(
                "cursor-pointer border-0 border-b-2 bg-transparent py-3 text-[13px] font-medium whitespace-nowrap transition-colors",
                tab === item.key ? "border-[#0066ff] text-[#0066ff]" : "border-transparent text-slate-500 hover:text-slate-900",
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex-1 overflow-y-auto p-6">
          {tab === "hot" ? (
            <div className="grid grid-cols-[repeat(auto-fill,minmax(136px,1fr))] gap-x-3 gap-y-3">
              {HOT_CITIES.map((city) => (
                <button
                  key={city}
                  type="button"
                  title={city}
                  onClick={() => { onPick(city); onClose(); }}
                  className={cn(
                    "cursor-pointer rounded-lg border-0 bg-transparent px-2 py-1.5 text-left text-[13.5px] break-words transition-colors",
                    value === city ? "bg-blue-50 font-semibold text-[#0066ff]" : "text-slate-700 hover:bg-slate-100",
                  )}
                >
                  {city}
                </button>
              ))}
            </div>
          ) : (
            <div className="space-y-5">
              {cityTabLetters(tab).map((letter) => (
                <div className="grid grid-cols-[24px_minmax(0,1fr)] items-start gap-3" key={letter}>
                  <span className="pt-1 text-[13px] font-semibold text-[#0066ff]">{letter}</span>
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(136px,1fr))] gap-x-2 gap-y-2">
                    {(CITY_GROUPS[letter] ?? []).map((city) => (
                      <button
                        key={city}
                        type="button"
                        title={city}
                        onClick={() => { onPick(city); onClose(); }}
                        className={cn(
                          "cursor-pointer rounded-md border-0 bg-transparent px-2 py-1 text-left text-[13px] leading-snug break-words transition-colors",
                          value === city ? "bg-blue-50 font-semibold text-[#0066ff]" : "text-slate-700 hover:bg-slate-100",
                        )}
                      >
                        {city}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/* 7 维筛选条只在「发现与对照」展示；看板视图由页面决定不渲染它。 */
export default function RoleFilterBar({
  filters,
  preferenceSaved,
  onChange,
  onReset,
  onSavePreference,
}: {
  filters: RoleFilters;
  preferenceSaved: boolean;
  onChange: (next: RoleFilters) => void;
  onReset: () => void;
  onSavePreference: () => void;
}) {
  const [cityOpen, setCityOpen] = useState(false);
  const activeCount = activeFilterCount(filters);
  const set = (facet: RoleFacet, value: string) => onChange({ ...filters, [facet]: value });
  return (
    <section aria-label="岗位筛选" className={cn(SURFACE_CARD, "relative flex flex-wrap items-center justify-between gap-2 px-3 py-2.5")}>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setCityOpen(true)}
          aria-haspopup="dialog"
          className={cn(TRIGGER, filters.city !== "全国" && TRIGGER_OPEN)}
        >
          <MapPin className="size-3.5 text-[#0066ff]" />
          <span>{filters.city}</span>
        </button>
        {FACET_ORDER.map((facet) => (
          <FacetPopover key={facet} facet={facet} value={filters[facet]} onChange={(value) => set(facet, value)} />
        ))}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {activeCount > 0 && !preferenceSaved ? (
          <button
            type="button"
            onClick={onSavePreference}
            className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-blue-50/70 px-2.5 text-[12px] font-medium text-[#0066ff] transition-colors hover:bg-blue-50"
          >
            <BookmarkPlus className="size-3.5" />
            保存为偏好
          </button>
        ) : null}
        <button
          type="button"
          onClick={onReset}
          className={cn(
            "h-8 cursor-pointer rounded-lg border-0 bg-transparent px-2.5 text-[12px] font-medium transition-colors",
            activeCount > 0 ? "text-slate-600 hover:bg-slate-100" : "text-slate-400 hover:bg-slate-100 hover:text-slate-700",
          )}
        >
          {activeCount > 0 ? `清空 (${activeCount})` : "清空"}
        </button>
      </div>
      <CityModal
        open={cityOpen}
        value={filters.city}
        onPick={(city) => onChange({ ...filters, city })}
        onClose={() => setCityOpen(false)}
      />
    </section>
  );
}
